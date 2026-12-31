"""Builds the graph from the downloaded files and writes it to Neo4j (`write_neo4j`).

`build()` only reads files, so it can be tested without a database. `write_neo4j()` marks the graph as loading (the chatbot then does not use it),
replaces everything in batches, and clears the mark.
No model is used. Every link names its source; a name that is on no reviewed list is left out and reported.
"""
from __future__ import annotations
import collections, html, json, re, zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from investigator.ingest import fetch_graph
from investigator.kg import names, ontology, parse_recalls

MIN_VEHICLES = 3                        # a plant is linked to a model year only when this many owners' vehicles show it
FIRST_COMPLAINT_YEAR = 2020
FORD = "company:ford-motor-company"


@dataclass
class Graph:
    entities: dict[str, dict] = field(default_factory=dict)
    aliases: set[tuple[str, str, str]] = field(default_factory=set)
    links: list[dict] = field(default_factory=list)
    sources: dict[str, dict] = field(default_factory=dict)
    complaints: dict[int, tuple] = field(default_factory=dict)
    report: dict = field(default_factory=dict)

    def add(self, kind: str, key: str, name: str, spellings=(), facts: dict | None = None, **ref) -> str:
        if kind not in ontology.KINDS:
            raise ValueError(f"kind not in the ontology: {kind}")
        i = f"{kind}:{key}"
        e = self.entities.setdefault(i, {"id": i, "kind": kind, "name": name, "facts": {}, "sales_family": None, "campno": None})
        e["facts"].update({k: v for k, v in (facts or {}).items() if v not in (None, "", [], {})}); e.update(ref)
        for s in (name, *spellings):
            if (n := names.norm(s)):
                self.aliases.add((n, i, s))
        return i

    def link(self, a: str, relation: str, b: str, source: str, *, years=None, known_on: str | None = None, valid_from=None, valid_to=None, facts=None, locator=None, quote=None) -> None:
        ontology.check(relation, self.entities[a]["kind"], self.entities[b]["kind"])
        if source not in self.sources:
            raise ValueError(f"link without a stored source: {source}")
        self.links.append({"from_id": a, "relation": relation, "to_id": b, "years": sorted(set(years)) if years else None, "valid_from": valid_from, "valid_to": valid_to, "known_on": known_on,
                           "facts": {k: v for k, v in (facts or {}).items() if v not in (None, "", [], {})}, "source_id": source, "locator": locator, "quote": quote})


class Builder:
    def __init__(self, root: Path | None = None):
        self.store = fetch_graph.Store(root)
        self.root, self.files = self.store.root, self.store.files
        self.g, self.names = Graph(), names.Names()
        self.skipped: dict[str, list] = collections.defaultdict(list)
        self._texts: dict[str, str] = {}

    # ---------------- helpers ----------------
    def json(self, name: str):
        return json.loads((self.root / name).read_text(encoding="utf-8"))

    def source(self, file: str, title: str, publisher: str, url: str | None = None, published: str | None = None, by_company: bool = False) -> str:
        """`by_company`: the company's own account (its filings and reports), as findings from it are labelled."""
        m = self.files[file]
        self.g.sources.setdefault(file, {"id": file, "title": title, "publisher": publisher, "url": url or m["url"], "published": published, "file": file, "sha256": m["sha256"],
                                         "by_company": by_company})
        return file

    def wiki(self, page: str) -> str:
        file = f"wikipedia/{page}.json"
        title = self.json(file)["parse"]["title"]
        return self.source(file, title, "Wikipedia", "https://en.wikipedia.org/wiki/" + title.replace(" ", "_"))

    def company(self, key: str) -> str:
        c = names.reference("companies")[key]
        return self.g.add("company", key, c["name"], c["spellings"])

    def system(self, raw: str) -> str | None:
        key = self.names.find("systems", raw)
        return self.g.add("system", key, names.reference("systems")[key]["name"], [s for s in names.reference("systems")[key]["spellings"]]) if key else None

    def place(self, parts: list[str], source: str) -> str:
        """The most exact place, with a chain up to its country. A key holds the whole chain, so two towns with one name stay apart."""
        below = None
        for i in range(len(parts)):
            chain = parts[i:]
            country = len(chain) == 1
            spellings = names.reference("countries").get(names.lookup("countries", chain[0]) or "", {}).get("spellings", []) if country else [", ".join(chain[:2])]
            here = self.g.add("place", names.slug(" ".join(chain)), chain[0], spellings, {"type": "country" if country else "city" if i == 0 else "state"})
            if below is None:
                exact = here
            elif not any(x["from_id"] == below and x["relation"] == "part_of" for x in self.g.links):
                self.g.link(below, "part_of", here, source)
            below = here
        return exact

    # ---------------- models, brands, plants ----------------
    def base(self) -> None:
        g = self.g
        self.company("ford-motor-company")
        ford_page = self.wiki("other/ford-motor-company")
        listing = self.source("complaints/2020-2024.zip", "Complaints received 2020 to 2024", "NHTSA", "https://www.nhtsa.gov/nhtsa-datasets-and-apis")
        for b in ("Ford", "Lincoln"):
            g.link(g.add("brand", b.lower(), b), "belongs_to", FORD, ford_page)
        ref = names.reference("models")
        for key, m in ref.items():
            g.add("model", key, m["name"], [*m["spellings"], f"{m['brand']} {m['name']}"], sales_family=m.get("sales_family"))
        for key, m in ref.items():
            g.link(f"model:{key}", "sold_under", f"brand:{m['brand']}", listing)
            if m.get("variant_of"):
                g.link(f"model:{key}", "variant_of", f"model:{m['variant_of']}", self.wiki(ref[m["variant_of"]]["wikipedia"]))
        vpic = self.source(next(f for f in sorted(self.files) if f.startswith("vpic/")), "Vehicle identification number decoder", "NHTSA", "https://vpic.nhtsa.dot.gov/decoder/")
        for key, p in names.reference("plants").items():
            src = self.wiki(p["wikipedia"]) if p["wikipedia"] else vpic
            i = g.add("plant", key, p["name"], p["spellings"])
            g.link(i, "located_in", self.place(p["place"], src), src)
            g.link(self.company(p["operator"]), "operates", i, src)

    # ---------------- recalls ----------------
    def recalls(self) -> None:
        g, ref = self.g, names.reference("caused_by")
        reports: dict[str, tuple[str, str]] = {}
        for f, m in self.files.items():
            if "RCLRPT" in f.upper():
                reports[m["campno"]] = max(reports.get(m["campno"], ("", "")), (m.get("loaded") or "", f))      # the latest version of each report
        records = {f[8:-5]: self.json(f)["results"][0]["recalls"][0] for f in self.files if f.startswith("recalls/") and f.count("/") == 1}
        parsed, received = {}, {}
        for n, r in sorted(records.items()):
            day = received[n] = (r["reportReceivedDate"] or "")[:10] or None
            loaded, file = reports[n]
            rep = parsed[n] = parse_recalls.parse(pdf_text(self.root / file), n)
            short = n[:6]
            page = self.source(f"recalls/{n}.json", f"Recall {short}", "NHTSA", f"https://www.nhtsa.gov/recalls?nhtsaId={short}", day)
            pdf = self.source(file, f"Ford's report on recall {short}", "Ford Motor Company, filed with NHTSA", None, loaded[:10] or day, by_company=True)
            me = g.add("recall", n, f"Recall {short}", [n, f"{short[:3]}-{short[3:]}", *([rep.ford_number] if rep.ford_number else [])],
                       {"subject": r["subject"], "date": day, "summary": r.get("summary"), "vehicles": r.get("potentialNumberOfUnitsAffected"), "cause": rep.cause,
                        "ford_number": rep.ford_number, "do_not_drive": r.get("parkIt") or None, "park_outside": r.get("parkOutSide") or None, "software_update": r.get("overTheAirUpdate") or None}, campno=n)
            years: dict[str, set[int]] = collections.defaultdict(set)
            for p in r["associatedProducts"]:
                if p["productMake"] not in ("FORD", "LINCOLN") or p.get("type") != "Vehicle":
                    self.skipped["products that are not Ford or Lincoln vehicles"].append(f"{short}: {p['productMake']} {p['productModel']}"); continue
                key = self.names.find("models", p["productModel"])
                if key:
                    years[key].update({int(p["productYear"])} if str(p["productYear"]).isdigit() and int(p["productYear"]) < 2100 else set())
            for key, ys in years.items():
                g.link(me, "affects", f"model:{key}", page, years=ys, known_on=day)
            self.recall_engines(me, r, page, day)
            if not years:
                self.skipped["recalls that reach no model"].append(f"{short}: {r['subject'][:70]}")
            for s in {s for c in r.get("components") or [] if (s := self.system(c["name"]))}:
                g.link(me, "concerns", s, page, known_on=day)
            if rep.supplier and (key := self.names.find("companies", rep.supplier)):
                co, known = self.company(key), loaded[:10] or day
                g.link(co, "supplied_part_in", me, pdf, known_on=known, facts={"parts": [{"name": a, **({"number": b} if b else {})} for a, b in rep.parts[:12]], "named_as": rep.supplier}, locator="Component manufacturer")
                if rep.supplier_country and (where := self.names.find("countries", rep.supplier_country)):
                    where = self.place([names.reference("countries")[where]["name"]], pdf)
                    if co != FORD and not any(x["from_id"] == co and x["relation"] == "located_in" and x["to_id"] == where for x in g.links):
                        g.link(co, "located_in", where, pdf, known_on=known)
                elif rep.supplier_country:
                    self.skipped["supplier countries not taken (on no list, or listed as a slip)"].append(f"{short}: {rep.supplier}, {rep.supplier_country}")
                blamed = ref["suppliers"].get(n)
                if blamed and blamed != key:
                    raise ValueError(f"caused_by.json names {blamed} for {short}, but the report's supplier is {key}")
                if blamed and rep.cause:
                    g.link(me, "caused_by", co, pdf, known_on=known, locator="Description of the cause", quote=rep.cause)
                elif key != "ford-motor-company" and n not in ref["not_the_supplier"] and day and day > ref["reviewed_through"]:
                    self.skipped["recall reports with a supplier, not yet reviewed for blame"].append(f"{short}: {rep.supplier}")
            if n in ref["plants"]:
                g.link(me, "caused_by", f"plant:{ref['plants'][n]}", pdf, known_on=loaded[:10] or day, locator="Description of the cause", quote=rep.cause)
        for n, r in records.items():
            text = " ".join(f"{r['summary'] or ''} {r['notes'] or ''}".split())
            told = {parse_recalls.campaign_number(x): x for x in re.findall(r"\b\d{2}[VE]-?\d{3}(?:000)?\b", text)}
            for old in dict.fromkeys([*parsed[n].related, *told]):
                if old == n:
                    continue
                if f"recall:{old}" not in g.entities:
                    self.skipped["earlier recalls that are not in the graph"].append(f"{n[:6]} names {old[:6]}"); continue
                if (received[old] or "") > (received[n] or ""):
                    continue                                                                               # named in a later addition: the other recall is the follow-up
                quote = next((s for s in re.split(r"(?<=\.)\s+", text) if old in told and told[old] in s), None)
                g.link(f"recall:{n}", "follows", f"recall:{old}", f"recalls/{n}.json" if quote else reports[n][1], known_on=received[n], quote=quote, locator=None if quote else "Related NHTSA recall number")
        self.received = received

    # ---------------- investigations ----------------
    def investigations(self) -> None:
        g = self.g
        with zipfile.ZipFile(self.root / "investigations/FLAT_INV.zip") as z:
            rows = [x.split("\t") for x in z.read("FLAT_INV.txt").decode("latin-1").splitlines()]
        src = self.source("investigations/FLAT_INV.zip", "Defect investigations", "NHTSA", "https://www.nhtsa.gov/nhtsa-datasets-and-apis")
        cases: dict[str, list] = collections.defaultdict(list)
        for x in rows:
            if len(x) > 10 and x[1] in ("FORD", "LINCOLN") and x[6][:4] >= "2018":
                cases[x[0]].append(x)
        for n, xs in sorted(cases.items()):
            opened, closed = day8(xs[0][6]), day8(xs[0][7])
            me = g.add("investigation", n, f"Investigation {n[:4]}-{n[4:]}", [n, n[:2] + n[2:4] + "-" + n[4:]], {"subject": xs[0][9].strip(), "opened": opened, "closed": closed, "summary": xs[0][10].strip()[:1500]})
            years: dict[str, set[int]] = collections.defaultdict(set)
            for x in xs:
                if (key := self.names.find("models", x[2])):
                    years[key].update({int(x[3])} if x[3].isdigit() and int(x[3]) < 2100 else set())
            for key, ys in years.items():
                g.link(me, "looks_into", f"model:{key}", src, years=ys, known_on=opened, locator=n)
            for s in {s for x in xs if x[4].strip() and (s := self.system(x[4].split(":")[0].strip()))}:
                g.link(me, "concerns", s, src, known_on=opened, locator=n)
            for c in {x[8].strip() for x in xs if x[8].strip()}:
                c = parse_recalls.campaign_number(c)
                if f"recall:{c}" not in g.entities:
                    self.skipped["recalls named by an investigation that are not in the graph"].append(f"{n}: {c[:6]}"); continue
                after = (self.received[c] or "") >= (opened or "")
                g.link(me, "led_to" if after else "reviewed", f"recall:{c}", src, known_on=self.received[c] if after else opened, locator=n)

    # ---------------- complaints and plants ----------------
    def owners(self) -> None:
        g = self.g
        codes = {p["vin_code"]: k for k, p in names.reference("plants").items() if p.get("vin_code")}
        models = names.reference("models")
        decoded: dict[tuple[str, str], set[str]] = collections.defaultdict(set)             # start of a vehicle number and plant code -> the models NHTSA's decoder gives
        for f in (f for f in self.files if f.startswith("vpic/")):
            for r in self.json(f)["Results"]:
                if r["Make"] in ("FORD", "LINCOLN") and len(r["VIN"]) == 11 and (k := names.lookup("models", r["Model"])):
                    decoded[(r["VIN"][3:8], r["VIN"][-1])].add(k)
        built: dict[tuple[str, str, int], set[str]] = collections.defaultdict(set)
        cases: dict[str, dict] = {}
        for p in fetch_graph.complaint_rows(self.store):
            if not p[5].isdigit() or not 2015 <= int(p[5]) <= 2030 or not (key := self.names.find("models", p[4])):
                continue
            year, vin = int(p[5]), p[14].strip().upper()
            seen = decoded.get((vin[3:8], vin[10])) if len(vin) >= 11 and vin[10] in codes else None
            if seen:
                key = names.reference("plants")[codes[vin[10]]].get("owners_mean", {}).get(key, key)      # a plant whose owners' model name means another model
                if key in seen or models[key].get("variant_of") in seen or models[key].get("decoded_as") in seen:
                    built[(codes[vin[10]], key, year)].add(p[1])
                else:
                    self.skipped["vehicle number does not fit the model the owner entered"].append(f"{key} {year}: decoded as {', '.join(sorted(seen))}")
            if year < FIRST_COMPLAINT_YEAR:
                continue
            c = cases.setdefault(p[1], {"model": key, "year": year, "received": day8(p[15]) or day8(p[16]), "systems": set(), "crash": False, "fire": False, "injured": 0, "deaths": 0, "text": p[19].strip()})
            if (s := self.system(p[11].split(":")[0])):
                c["systems"].add(s)
            c["crash"] |= p[6] == "Y"; c["fire"] |= p[8] == "Y"
            c["injured"] = max(c["injured"], int(p[9] or 0)); c["deaths"] = max(c["deaths"], int(p[10] or 0))
        vpic = next(f for f in sorted(self.files) if f.startswith("vpic/"))
        by_pair: dict[tuple[str, str], dict[int, int]] = collections.defaultdict(dict)
        for (plant, model, year), who in built.items():
            if len(who) >= MIN_VEHICLES:
                by_pair[(plant, model)][year] = len(who)
            else:
                self.skipped["plant and model year seen on fewer than 3 vehicles"].append(f"{plant}, {model} {year}: {len(who)}")
        for (plant, model), ys in sorted(by_pair.items()):
            g.link(f"plant:{plant}", "builds", f"model:{model}", vpic, years=ys, facts={"vehicles_seen": sum(ys.values()), "by_year": {str(y): n for y, n in sorted(ys.items())}})
        listing = "complaints/2020-2024.zip"
        tally: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
        for odi, c in cases.items():
            g.complaints[int(odi)] = (int(odi), f"model:{c['model']}", c["year"], c["received"], sorted(c["systems"]), c["crash"], c["fire"], c["injured"], c["deaths"], c["text"])
            for s in c["systems"]:
                tally[(c["model"], s)].append(c)
        for (model, s), cs in sorted(tally.items()):
            n = collections.Counter(c["year"] for c in cs)
            g.link(f"model:{model}", "has_complaints_about", s, listing, years=n, facts={"complaints": len(cs), "crashes": sum(c["crash"] for c in cs), "fires": sum(c["fire"] for c in cs), "by_year": {str(y): k for y, k in sorted(n.items())}})

    # ---------------- companies ----------------
    def companies(self) -> None:
        for x in names.reference("supplier_shares"):
            m = self.files[x["file"]]
            text = " ".join(re.sub(r"<[^>]+>", " ", html.unescape((self.root / x["file"]).read_text(encoding="utf-8", errors="ignore"))).split())
            if x["quote"] not in text:
                raise ValueError(f"the quoted share is not in {x['file']}: {x['quote'][:60]}")
            src = self.source(x["file"], f"{names.reference('companies')[x['company']]['name']} annual report, filed {m['filed']}", "SEC", None, m["filed"], by_company=True)
            self.g.link(self.company(x["company"]), "supplies", FORD, src, known_on=m["filed"], facts={"share_of_its_sales_pct": x["share_pct"]}, quote=x["quote"])
        for x in names.reference("takeovers"):
            self.g.link(self.company(x["company"]), "took_over", self.company(x["took_over"]), self.cite(x["file"]), valid_from=x["completed"], quote=self.quoted(x["file"], x["quote"]))

    # ---------------- engines ----------------
    def engines(self) -> None:
        """Which engine each model is offered with, by model year, from NHTSA's decoder: a decoded vehicle number belongs to the first family in
        reference/engines.json whose every `match` field holds (fields the decoder gives). A number that matches none takes the family of the other
        numbers with the same model, model year and engine code (the vehicle number's eighth character) when they all agree; otherwise it is
        reported. A family's brand name (EcoBoost, Power Stroke, Coyote) needs a quote that the loader finds in its source (`named_by`); a family
        without one is named only by what the decoder gives (size, cylinders, Ti-VCT, hybrid). Battery-electric vehicles have no engine."""
        g, ref = self.g, names.reference("engines")
        for key, e in ref.items():
            named = {"name_source": g.sources[self.cite(e["named_by"]["file"])]["url"], "name_quote": self.quoted(e["named_by"]["file"], e["named_by"]["quote"])} if e.get("named_by") else {}
            g.add("engine", key, e["name"], e["spellings"], {**e["facts"], **named})
        vpic = next(f for f in sorted(self.files) if f.startswith("vpic/"))
        seen: dict[str, tuple] = {}
        for f in (f for f in sorted(self.files) if f.startswith("vpic/")):
            for r in self.json(f)["Results"]:
                if r["Make"] in ("FORD", "LINCOLN") and len(r["VIN"]) == 11 and str(r.get("ModelYear") or "").isdigit() and int(r["ModelYear"]) >= 2015 and (k := names.lookup("models", r["Model"])) \
                        and "BEV" not in (r.get("ElectrificationLevel") or ""):
                    said = f"{r.get('DisplacementL') or '?'} L, {r.get('EngineCylinders') or '?'} cylinders, {r.get('EngineModel') or 'no engine model'}"
                    seen.setdefault(r["VIN"], (k, int(r["ModelYear"]), r["VIN"][7], engine_family(r, ref), said))
        by_code: dict[tuple, set[str]] = collections.defaultdict(set)
        for k, y, c, fam, _ in seen.values():
            if fam:
                by_code[(k, y, c)].add(fam)
        uses: dict[tuple[str, str], collections.Counter] = collections.defaultdict(collections.Counter)
        for k, y, c, fam, said in seen.values():
            if fam is None and len(by_code[(k, y, c)]) == 1:
                fam = next(iter(by_code[(k, y, c)]))
                self.skipped["engines taken from other numbers with the same engine code"].append(f"{k} {y}")
            if fam:
                uses[(k, fam)][y] += 1
            else:
                self.skipped["decoded vehicle numbers whose engine is on no reviewed list"].append(f"{k} {y}: {said}")
        for (k, fam), ys in sorted(uses.items()):
            g.link(f"model:{k}", "uses", f"engine:{fam}", vpic, years=ys, facts={"vehicle_number_patterns": sum(ys.values()), "by_year": {str(y): n for y, n in sorted(ys.items())}})
        self.skipped["engine families no decoded vehicle number reached"] += sorted(set(ref) - {fam for _, fam in uses})

    def recall_engines(self, me: str, r: dict, page: str, day: str | None) -> None:
        """The engines a recall covers, from the reviewed list (reference/recall_engines.json), each with the sentence of the recall's own summary
        that names it; the sentence must be in the summary. A recall received after the list was reviewed is reported, not guessed."""
        ref, n = names.reference("recall_engines"), me[7:]
        text = " ".join(f"{r['subject'] or ''}. {r['summary'] or ''}".split())
        for x in ref["recalls"].get(n, []):
            if x["quote"] not in text:
                raise ValueError(f"recall_engines.json quotes words that are not in recall {n[:6]}: {x['quote'][:60]}")
            self.g.link(me, "covers_engine", f"engine:{x['engine']}", page, known_on=day, quote=x["quote"])
        if n not in ref["recalls"] and day and day > ref["reviewed_through"]:
            self.skipped["recalls received after the engine list was reviewed"].append(n[:6])

    # ---------------- events and rules ----------------
    def text(self, file: str) -> str:
        """A source's words, as a quote must appear in them: Wikipedia without its markup, filings and Federal Register texts without tags."""
        if file not in self._texts:
            raw = (self.root / file).read_text(encoding="utf-8", errors="ignore")
            raw = plain_wiki(json.loads(raw)["parse"]["wikitext"]["*"]) if file.startswith("wikipedia/") else re.sub(r"<[^>]+>", " ", html.unescape(raw))
            self._texts[file] = " ".join(raw.split())
        return self._texts[file]

    def quoted(self, file: str, quote: str) -> str:
        q = " ".join(quote.split())
        if q not in self.text(file):
            raise ValueError(f"the quote is not in {file}: {q[:80]}")
        return q

    def cite(self, file: str) -> str:
        """The stored source for a file an event or rule quotes."""
        m = self.files[file]
        if file.startswith("wikipedia/"):
            return self.wiki(file[10:-5])
        if file.startswith("federal-register/"):
            return self.source(file, m["title"], "Federal Register", None, m["published"])
        return self.source(file, f"Ford Motor Company current report (8-K), filed {m['filed']}", "Ford Motor Company, filed with the SEC", None, m["filed"], by_company=True)

    def events(self) -> None:
        """Events from reference/events.json. Every link quotes its source and counts as known from the source's own date; a source with no
        date (Wikipedia) gives none, so a question with a cutoff leaves the link out (undated sources are excluded, as everywhere else). A link
        from Ford's own filing is marked `by_company`."""
        g = self.g
        for key, e in names.reference("events").items():
            me = g.add("event", key, e["name"], e["spellings"], {"type": e["type"], "date": e["started"], "started": e["started"], "ended": e["ended"],
                                                               "precision": e["precision"], "description": self.quoted(e["source"], e["quote"]), "source_id": self.cite(e["source"])})
            for x in e["links"]:
                src = self.cite(x["file"])
                to = self.place(x["to"], src) if x["relation"] == "happened_in" else self.company(x["to"][8:]) if x["to"].startswith("company:") else x["to"]
                g.link(me, x["relation"], to, src, known_on=g.sources[src]["published"], valid_from=e["started"], valid_to=e["ended"], quote=self.quoted(x["file"], x["quote"]),
                       facts={"by_company": g.sources[src]["by_company"]})

    def rules(self) -> None:
        """Federal Register documents from reference/rules.json (tariffs and the clean vehicle credit). The date a proclamation or order was
        signed is read from its own text; what it changes or carries out, and the places it names, are quoted from it."""
        g, ref = self.g, names.reference("rules")
        for key, x in ref.items():
            m = self.files[x["file"]]
            self.cite(x["file"])
            signed = re.search(re.escape(x["name"]) + r" of ([A-Z][a-z]+ \d{1,2}, \d{4})", self.text(x["file"]))
            g.add("rule", key, x["name"], [m["title"], key, *x["spellings"]],
                  {"title": m["title"], "type": x["type"], "date": m["published"], "published": m["published"], "covers": x["covers"], "document_number": key, "source_id": self.cite(x["file"]),
                   "signed": datetime.strptime(signed.group(1), "%B %d, %Y").date().isoformat() if signed else None})
        for key, x in ref.items():
            src = self.cite(x["file"])
            for link in x["links"]:
                to = self.place(link["to"], src) if link["relation"] == "applies_to" else f"rule:{link['to']}"
                g.link(f"rule:{key}", link["relation"], to, src, known_on=self.files[x["file"]]["published"], quote=self.quoted(x["file"], link["quote"]))

    def build(self) -> Graph:
        self.base(); self.engines(); self.recalls(); self.investigations(); self.owners(); self.companies(); self.events(); self.rules()
        g = self.g
        kinds = collections.Counter(e["kind"] for e in g.entities.values())
        g.report = {"things": dict(kinds), "links": dict(collections.Counter(x["relation"] for x in g.links)), "complaints": len(g.complaints), "sources": len(g.sources),
                    "unmatched_names": self.names.unmatched, "left_out": {k: {"count": len(v), "examples": sorted(set(v))[:15]} for k, v in self.skipped.items()}}
        return g




def day8(s: str) -> str | None:
    s = s.strip()
    try:
        return date(int(s[:4]), int(s[4:6]), int(s[6:8])).isoformat() if len(s) == 8 else None
    except ValueError:
        return None


def engine_family(r: dict, ref: dict) -> str | None:
    """The first family in reference/engines.json whose every `match` field holds for one decoded vehicle number, or None."""
    try:
        litres = f"{float(r.get('DisplacementL') or ''):.1f}"
    except ValueError:
        return None
    have = {"litres": litres, "cylinders": int(r["EngineCylinders"]) if str(r.get("EngineCylinders") or "").isdigit() else None, "turbo": r.get("Turbo") == "Yes",
            "fuel": "diesel" if "diesel" in (r.get("FuelTypePrimary") or "").lower() else "gasoline", "hybrid": "HEV" in (r.get("ElectrificationLevel") or "")}
    said = re.sub(r"[^a-z0-9]", "", (r.get("EngineModel") or "").lower())
    for key, e in ref.items():
        for m in e["match"]:
            words = [re.sub(r"[^a-z0-9]", "", w.lower()) for w in m.get("engine_model", [])]
            if all(have[k] == v for k, v in m.items() if k != "engine_model") and (not words or any(w in said for w in words)):
                return key
    return None


def plain_wiki(t: str) -> str:
    """Wikipedia's wikitext as the words a reader sees: no references, templates, tags, bold or link brackets."""
    t = re.sub(r"<ref[^>/]*/>", "", t)
    t = re.sub(r"<ref[^>]*>.*?</ref>", "", t, flags=re.S)
    for _ in range(4):
        t = re.sub(r"\{\{[^{}]*\}\}", "", t)
    t = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", t)
    t = re.sub(r"'{2,3}", "", t)
    return html.unescape(re.sub(r"<[^>]+>", "", t))


def pdf_text(path: Path) -> str:
    import pypdfium2 as pdfium
    d = pdfium.PdfDocument(str(path))
    try:
        return "\n".join(d[i].get_textpage().get_text_range() for i in range(len(d)))
    finally:
        d.close()


# ---------------- Neo4j ----------------
NEO4J_BATCH = 1000
NEO4J_MAX_NODES, NEO4J_MAX_RELS = 180_000, 360_000              # AuraDB Free stops at 200,000 nodes and 400,000 relationships
LABEL = {k: k.capitalize() for k in ontology.KINDS}
SCHEMA = (
    "CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (e:Entity) REQUIRE e.id IS UNIQUE",
    "CREATE CONSTRAINT source_id IF NOT EXISTS FOR (s:Source) REQUIRE s.id IS UNIQUE",
    "CREATE CONSTRAINT complaint_id IF NOT EXISTS FOR (c:Complaint) REQUIRE c.id IS UNIQUE",
    "CREATE CONSTRAINT meta_id IF NOT EXISTS FOR (m:Meta) REQUIRE m.id IS UNIQUE",
    "DROP INDEX alias_text IF EXISTS",                       # the spellings are a list on each thing now (no Alias nodes); 807 things need no index
    "CREATE INDEX entity_kind IF NOT EXISTS FOR (e:Entity) ON (e.kind)",
    "CREATE INDEX recall_date IF NOT EXISTS FOR (r:Recall) ON (r.date)",
    "CREATE INDEX complaint_model IF NOT EXISTS FOR (c:Complaint) ON (c.model_id, c.model_year)",
)


def _day(v):
    return date.fromisoformat(v[:10]) if isinstance(v, str) and v else (v or None)


DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _props(facts: dict) -> dict:
    """The facts with a plain value (text, a number, true or false, a date, a list of one of those) as properties; ISO dates become Neo4j dates.
    Maps and lists of maps stay in `facts` only."""
    out = {}
    for k, v in facts.items():
        v = date.fromisoformat(v) if isinstance(v, str) and DAY.fullmatch(v) else v
        if isinstance(v, (str, int, float, bool, date)) or (isinstance(v, list) and v and len({type(x) for x in v}) == 1 and isinstance(v[0], (str, int, float, bool))):
            out[k] = v
    return out


def _batches(rows: list, n: int = NEO4J_BATCH):
    for i in range(0, len(rows), n):
        yield rows[i:i + n]


def neo4j_rows(g: Graph) -> dict[str, list]:
    """The graph as rows for Neo4j. Every fact with a plain value is a property of its own (`_props`), so a query can filter on it; the full
    facts, maps included (by_year, parts, shares), are also kept as JSON text in `facts`."""
    ents = [{**_props(e["facts"]), "id": e["id"], "kind": e["kind"], "name": e["name"], "facts": json.dumps(e["facts"], ensure_ascii=False, default=str),
             "sales_family": e["sales_family"], "campno": e["campno"]} for e in g.entities.values()]
    seen: dict[tuple[str, str], str] = {}
    for a, i, s in sorted(g.aliases):
        seen.setdefault((a, i), s)
    spelled: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
    for (a, i), s in seen.items():
        spelled[i].append((a, s))
    for e in ents:                                           # every lower-case spelling, and the same spellings as written (same order)
        e["aliases"], e["spellings"] = [a for a, _ in spelled[e["id"]]], [s for _, s in spelled[e["id"]]]
    links: dict[str, list] = collections.defaultdict(list)
    for n, x in enumerate(g.links, 1):
        f = x["facts"]
        parts = f.get("parts") or []
        links[x["relation"]].append({"a": x["from_id"], "b": x["to_id"], "p": {**_props(f),
            "id": n, "years": x["years"], "valid_from": _day(x["valid_from"]), "valid_to": _day(x["valid_to"]), "known_on": _day(x["known_on"]), "quote": x["quote"],
            "locator": x["locator"], "source_id": x["source_id"], "facts": json.dumps(f, ensure_ascii=False, default=str),
            "first_part": (parts[0].get("name") if parts and isinstance(parts[0], dict) else None)}})
    complaints = [{"id": c[0], "model_id": c[1], "model_year": c[2], "received": _day(c[3]), "systems": list(c[4] or []), "crash": c[5], "fire": c[6], "injured": c[7], "deaths": c[8]}
                  for c in g.complaints.values()]
    sources = [{**{k: s[k] for k in ("id", "title", "publisher", "url", "file", "sha256", "by_company")}, "published": _day(s["published"])} for s in g.sources.values()]
    return {"entities": ents, "links": links, "complaints": complaints, "sources": sources}


def write_neo4j(g: Graph, progress=print) -> dict:
    """Replace the whole graph in Neo4j. While it runs the Meta node says `loading`, so the chatbot uses the general path instead."""
    from investigator.kg import neo4j_db as nd
    rows = neo4j_rows(g)
    nodes = len(rows["entities"]) + len(rows["sources"]) + len(rows["complaints"]) + 1
    rels = sum(len(v) for v in rows["links"].values()) + sum(1 + len(c["systems"]) for c in rows["complaints"])
    if nodes > NEO4J_MAX_NODES or rels > NEO4J_MAX_RELS:
        raise ValueError(f"too large for AuraDB Free: {nodes} nodes, {rels} relationships")
    for q in SCHEMA:
        nd.run(q)
    nd.write("MERGE (m:Meta {id: 'graph'}) SET m.loading = true")
    nd.forget()
    nd.run("MATCH (n) WHERE NOT n:Meta CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 5000 ROWS")
    for b in _batches(rows["sources"]):
        nd.write("UNWIND $rows AS r CREATE (s:Source) SET s = r", {"rows": b})
    for kind, label in LABEL.items():
        for b in _batches([e for e in rows["entities"] if e["kind"] == kind]):
            nd.write(f"UNWIND $rows AS r CREATE (e:Entity:{label}) SET e = r", {"rows": b})
    for relation, part in rows["links"].items():
        for b in _batches(part):
            nd.write(f"UNWIND $rows AS r MATCH (a:Entity {{id: r.a}}) MATCH (b:Entity {{id: r.b}}) CREATE (a)-[l:{relation.upper()}]->(b) SET l = r.p", {"rows": b})
    progress(f"  {len(rows['entities'])} things, {sum(len(v) for v in rows['links'].values())} links written")
    for b in _batches(rows["complaints"], 2000):
        nd.write("""UNWIND $rows AS r MATCH (m:Model {id: r.model_id}) CREATE (c:Complaint) SET c = r CREATE (c)-[:ABOUT_MODEL]->(m)
                    WITH c, r UNWIND r.systems AS sid MATCH (y:System {id: sid}) CREATE (c)-[:ABOUT_SYSTEM]->(y)""", {"rows": b})
    progress(f"  {len(rows['complaints'])} complaints written")
    counts = {"things": len(rows["entities"]), "links": sum(len(v) for v in rows["links"].values()), "complaints": len(rows["complaints"]), "nodes": nodes, "relationships": rels}
    nd.write("MATCH (m:Meta {id: 'graph'}) SET m.loading = false, m.loaded_at = datetime(), m.counts = $c", {"c": json.dumps(counts)})
    nd.forget()
    return counts


def check_neo4j(conn) -> list[tuple[str, bool, str]]:
    """What must hold for the loaded graph: (what, passed, detail). `conn` (Postgres) is used only to look up the sales models."""
    from investigator.kg.neo4j_db import read
    out = []
    bad = []
    for r in read("MATCH (a:Entity)-[l]->(b:Entity) RETURN toLower(type(l)) AS rel, a.kind AS a, b.kind AS b, count(*) AS n"):
        try:
            ontology.check(r["rel"], r["a"], r["b"])
        except ValueError as e:
            bad.append(f"{e} ({r['n']})")
    out.append(("every link is allowed by the ontology", not bad, "; ".join(bad)))
    n = read("MATCH ()-[l:CAUSED_BY]->() WHERE coalesce(l.quote, '') = '' RETURN count(l) AS n")[0]["n"]
    out.append(("every 'caused by' link has a quote", n == 0, f"{n} without"))
    quoted = ["COVERS_ENGINE", "AFFECTED", "INVOLVED", "HAPPENED_IN", "APPLIES_TO", "AMENDS", "CARRIES_OUT"]
    n = read("MATCH ()-[l]->() WHERE type(l) IN $t AND coalesce(l.quote, '') = '' RETURN count(l) AS n", {"t": quoted})[0]["n"]
    out.append(("every engine, event and rule link quotes its source", n == 0, f"{n} without"))
    n = read("MATCH (e:Event) WHERE e.date IS NULL OR NOT EXISTS { MATCH (e)-[]->() } RETURN count(e) AS n")[0]["n"]
    out.append(("every event has a start date and a link", n == 0, f"{n} without"))
    n = read("MATCH (r:Rule) WHERE r.date IS NULL RETURN count(r) AS n")[0]["n"]
    out.append(("every rule has a publication date", n == 0, f"{n} without"))
    timed = [r.name.upper() for r in ontology.RELATIONS.values() if r.years]
    n = read("MATCH ()-[l]->() WHERE type(l) IN $t AND l.years IS NULL RETURN count(l) AS n", {"t": timed})[0]["n"]
    out.append(("links around a model carry model years", n == 0, f"{n} without"))
    lonely = [r["c"] for r in read("MATCH (e:Recall) WHERE NOT EXISTS { MATCH (e)-[:AFFECTS]->() } RETURN e.campno AS c ORDER BY c")]
    known = set(names.reference("recalls_without_model"))
    out.append(("every recall reaches a model or is on the list of parts-only recalls", set(lonely) <= known, ", ".join(sorted(set(lonely) - known))))
    fams = [r["f"] for r in read("MATCH (e:Entity) WHERE e.sales_family IS NOT NULL RETURN DISTINCT e.sales_family AS f")]
    have = {r[0] for r in conn.execute("select id from public.model_families where id = any(%s)", (fams,)).fetchall()} if fams else set()
    gone = sorted(set(fams) - have)
    out.append(("every sales model named in the graph exists", not gone, ", ".join(gone)))
    n = read("""MATCH (m:Model)-[l:HAS_COMPLAINTS_ABOUT]->(y:System)
                WHERE l.complaints <> COUNT { MATCH (c:Complaint) WHERE c.model_id = m.id AND y.id IN c.systems } RETURN count(l) AS n""")[0]["n"]
    out.append(("complaint counts match the stored complaints", n == 0, f"{n} differ"))
    t = read("""MATCH (m:Meta {id: 'graph'}) RETURN m.loading AS loading, COUNT { MATCH (:Entity) } AS things, COUNT { MATCH (:Entity)-[]->(:Entity) } AS links,
                COUNT { MATCH (:Complaint) } AS complaints, COUNT { MATCH (n) } AS nodes, COUNT { MATCH ()-[]->() } AS rels""")
    t = t[0] if t else {"loading": None, "things": 0, "links": 0, "complaints": 0, "nodes": 0, "rels": 0}
    out.append(("the graph is loaded", t["loading"] is False and t["things"] > 0 and t["links"] > 0, f"{t['things']} things, {t['links']} links, {t['complaints']} complaints"))
    out.append(("below the AuraDB Free limits", t["nodes"] < NEO4J_MAX_NODES and t["rels"] < NEO4J_MAX_RELS, f"{t['nodes']} nodes, {t['rels']} relationships"))
    return out
