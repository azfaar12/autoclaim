"""Downloads the public Ford data the knowledge graph is built from. Nothing is parsed into the database here.

Files go to data/ford-graph/<source>/ (git-ignored) with one manifest: url, date, size, checksum. A file already there is kept, so a stopped run continues where it left off.
Each source stands alone: one that fails is reported and does not stop the others. Requests to one site are spaced out.
"""
from __future__ import annotations
import hashlib, io, json, re, threading, time, zipfile
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit
import httpx

from investigator.core.config import REPO_ROOT, corpus_dir

UA = {"User-Agent": "Mozilla/5.0 (compatible; investigator-fetch/1.0)"}
MAX_BYTES = 200 * 1024 * 1024
SINCE = 2021
PAUSE = {"www.sec.gov": 0.15, "efts.sec.gov": 0.3, "en.wikipedia.org": 1.5, "query.wikidata.org": 1.5, "vpic.nhtsa.dot.gov": 1.0, "api.nhtsa.gov": 1.2, "static.nhtsa.gov": 0.5}
FLAT = "https://static.nhtsa.gov/odi/ffdd"


class TooBig(ValueError):
    pass


class Refused(RuntimeError):
    """The site said no (403 or a repeated 429). It is not asked again in this run: wait and run the command later."""


class Store:
    def __init__(self, root: Path | None = None):
        self.root = root or REPO_ROOT / "data" / "ford-graph"
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "manifest.json"
        self.files: dict[str, dict] = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        self.lock, self.failed = threading.Lock(), []
        self.next: dict[str, float] = {}
        self.refused: dict[str, int] = {}                                   # host: refusals in a row
        self.http = httpx.Client(headers=UA, timeout=90, follow_redirects=True)

    def _wait(self, url: str) -> None:
        host = urlsplit(url).netloc
        with self.lock:
            at = max(time.monotonic(), self.next.get(host, 0))
            self.next[host] = at + PAUSE.get(host, 0.25)
        time.sleep(max(0, at - time.monotonic()))

    def read(self, url: str, **kw) -> bytes:
        """One request with retries for a busy or dropped connection, never more than MAX_BYTES."""
        host = urlsplit(url).netloc
        if self.refused.get(host, 0) >= 3:
            raise Refused(f"{host} is refusing requests")
        for attempt in range(4):
            self._wait(url)
            try:
                with self.http.stream(kw.pop("method", "GET") if attempt == 0 else ("POST" if "json" in kw or "data" in kw else "GET"), url, **kw) as r:
                    if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                        time.sleep(3 * (attempt + 1)); continue
                    if r.status_code in (403, 429):
                        self.refused[host] = self.refused.get(host, 0) + 1
                    r.raise_for_status()
                    self.refused[host] = 0
                    buf = io.BytesIO()
                    for part in r.iter_bytes():
                        buf.write(part)
                        if buf.tell() > MAX_BYTES:
                            raise TooBig(f"larger than {MAX_BYTES >> 20} MB")
                    return buf.getvalue()
            except httpx.TransportError:
                if attempt == 3:
                    raise
                time.sleep(3 * (attempt + 1))
        raise RuntimeError("no response")

    def has(self, name: str) -> bool:
        return name in self.files and (self.root / name).exists()

    def put(self, name: str, body: bytes, url: str, **more) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(body); tmp.replace(path)
        with self.lock:
            self.files[name] = {"url": url, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(), "fetched": datetime.now(timezone.utc).isoformat(timespec="seconds"), **more}

    def get(self, name: str, url: str, check: Callable[[bytes], bool] | None = None, more: dict | None = None, **kw) -> bytes | None:
        """The file's content, downloaded when it is not there yet; None (and a note in `failed`) when that is not possible."""
        if self.has(name):
            return (self.root / name).read_bytes()
        try:
            body = self.read(url, **kw)
            if check and not check(body):
                raise ValueError(f"unexpected content: {body[:60]!r}")
            self.put(name, body, url, **(more or {}))
            return body
        except Exception as e:
            with self.lock:
                self.failed.append({"file": name, "url": url, "error": f"{type(e).__name__}: {str(e)[:140]}"})
            return None

    def save(self) -> None:
        with self.lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(dict(sorted(self.files.items())), indent=1, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)


def _each(fn, items, workers: int = 4) -> list:
    with ThreadPoolExecutor(workers) as p:
        return list(p.map(fn, items))


def _json(b: bytes | None):
    return json.loads(b) if b else None


is_zip = lambda b: b[:2] == b"PK"                                                # noqa: E731
is_pdf = lambda b: b[:5] == b"%PDF-"                                             # noqa: E731
is_json = lambda b: b[:1] in b"{["                                               # noqa: E731


# ---------------- NHTSA ----------------
def ford_campaigns(since: int = SINCE) -> list[str]:
    """Recall numbers reported by Ford itself, from the recall file already loaded."""
    from investigator.ingest.recalls import stream_rows
    out = set()
    for r in stream_rows({"FORD", "LINCOLN"}):
        n = r["CAMPNO"]
        if n[:2].isdigit() and since - 2000 <= int(n[:2]) < 50 and r["MFGTXT"].upper().startswith("FORD"):
            out.add(n)
    return sorted(out)


def recall_reports(s: Store) -> None:
    """Every Ford recall's record and its Part 573 report (names the supplier of the part) and chronology (how the fault was found)."""
    def one(n: str) -> None:
        d = _json(s.get(f"recalls/{n}.json", f"https://api.nhtsa.gov/safetyIssues/byNhtsaId?nhtsaId={n}", is_json))
        for rec in ((d or {}).get("results") or [{}])[0].get("recalls", []):
            for doc in rec.get("associatedDocuments") or []:
                name, about = doc.get("fileName") or "", (doc.get("summary") or "").lower()
                if name.upper().startswith("RCLRPT") or "chronology" in about or "supplier contact" in about:
                    s.get(f"recalls/docs/{name}", doc["url"], is_pdf, {"campno": n, "about": doc.get("summary"), "loaded": doc.get("loadDate")})
    _each(one, ford_campaigns())


def flat_files(s: Store) -> None:
    for name, url in {"investigations/FLAT_INV.zip": f"{FLAT}/inv/FLAT_INV.zip", "complaints/2020-2024.zip": f"{FLAT}/cmpl/COMPLAINTS_RECEIVED_2020-2024.zip",
                      "complaints/2025-2026.zip": f"{FLAT}/cmpl/COMPLAINTS_RECEIVED_2025-2026.zip", "bulletins/2020-2024.zip": f"{FLAT}/tsbs/MFR_COMMS_RECEIVED_2020-2024.zip",
                      "bulletins/2025-2026.zip": f"{FLAT}/tsbs/MFR_COMMS_RECEIVED_2025-2026.zip"}.items():
        s.get(name, url, is_zip)
    for name, url in {"investigations/INV.txt": f"{FLAT}/inv/INV.txt", "complaints/CMPL.txt": f"{FLAT}/cmpl/CMPL.txt", "bulletins/TSBS.txt": f"{FLAT}/tsbs/TSBS.txt"}.items():
        s.get(name, url)


def complaint_rows(s: Store) -> Iterator[list[str]]:
    """Ford and Lincoln rows of the complaint files, fields in the order CMPL.txt gives."""
    for name in ("complaints/2020-2024.zip", "complaints/2025-2026.zip"):
        if not s.has(name):
            continue
        with zipfile.ZipFile(s.root / name) as z:
            for member in z.namelist():
                with z.open(member) as f:
                    for raw in f:
                        p = raw.decode("latin-1").rstrip("\r\n").split("\t")
                        if len(p) > 20 and p[3].strip().upper() in ("FORD", "LINCOLN"):
                            yield p


def vin_decodes(s: Store) -> None:
    """Plant, engine and equipment per kind of vehicle: one VIN for each model, year, version (characters 4 to 8) and plant (character 11)."""
    pick: dict[tuple, tuple[str, str]] = {}
    for p in complaint_rows(s):
        vin, year = p[14].strip().upper(), p[5].strip()
        if re.fullmatch(r"[A-HJ-NPR-Z0-9]{11,17}", vin) and year.isdigit() and SINCE - 6 <= int(year) <= 2030:
            pick.setdefault((p[4].strip(), year, vin[3:8], vin[10]), (vin[:8] + "*" + vin[9:11], year))      # the serial number is never sent or kept
    todo = sorted(set(pick.values()))
    chunks = [todo[i:i + 50] for i in range(0, len(todo), 50)]
    for i, chunk in enumerate(chunks):
        s.get(f"vpic/batch-{i:03d}.json", "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVINValuesBatch/", is_json, method="POST",
              data={"format": "json", "data": ";".join(f"{v},{y}" for v, y in chunk)})


def ratings(s: Store) -> None:
    base = "https://api.nhtsa.gov/SafetyRatings"
    def year_make(ym):
        y, make = ym
        d = _json(s.get(f"ratings/{y}-{make}.json", f"{base}/modelyear/{y}/make/{make}", is_json))
        for m in (d or {}).get("Results", []):
            slug = re.sub(r"\W+", "-", m["Model"]).strip("-").lower()
            v = _json(s.get(f"ratings/models/{y}-{make}-{slug}.json", f"{base}/modelyear/{y}/make/{make}/model/{quote(m['Model'], safe='')}", is_json))
            for x in (v or {}).get("Results", []):
                if x.get("VehicleId"):
                    s.get(f"ratings/vehicles/{x['VehicleId']}.json", f"{base}/VehicleId/{x['VehicleId']}", is_json)
    _each(year_make, [(y, m) for y in range(SINCE, 2028) for m in ("ford", "lincoln")])


# ---------------- SEC ----------------
ARCHIVE = "https://www.sec.gov/Archives/edgar/data"


def sec_more(s: Store) -> None:
    """Ford's 8-Ks with their exhibits, proxy statements, conflict-minerals reports, and the subsidiary list of each 10-K."""
    d = json.loads((corpus_dir() / "ford-submissions.json").read_text(encoding="utf-8"))["filings"]["recent"]
    for i, form in enumerate(d["form"]):
        filed, acc = d["filingDate"][i], d["accessionNumber"][i].replace("-", "")
        if form not in ("8-K", "DEF 14A", "SD", "10-K") or int(filed[:4]) < SINCE:
            continue
        base = f"{ARCHIVE}/37996/{acc}"
        idx = _json(s.get(f"sec/index/{acc}.json", f"{base}/index.json", is_json))
        names = [x["name"] for x in (idx or {}).get("directory", {}).get("item", [])]
        docs = [n for n in names if re.search(r"\.html?$", n, re.I) and not re.match(r"R\d+\.htm|.*-index", n, re.I)]
        if form == "10-K":
            docs = [n for n in docs if re.search(r"(?:ex|exhibit)[-_]?21", n, re.I)]
        for n in docs[:8]:
            s.get(f"sec/{form.replace(' ', '').lower()}/{filed}-{acc}-{n}", f"{base}/{n}", more={"form": form, "filed": filed, "items": d["items"][i], "accession": d["accessionNumber"][i], "main": n == d["primaryDocument"][i]})


PARTS_SIC = {"3714", "3711", "3713", "3465", "3011", "3694", "3690", "3691", "3647", "3089", "2396", "2531", "3230", "3559", "3563", "3585", "3640", "3678", "3679", "3674", "3672", "3490", "3460", "3350", "3353", "3334", "3310", "3312", "3317", "3320", "3360", "3060", "3069", "3050", "2821", "2221", "2200", "3560", "3569", "3823", "3829", "3651", "4213", "7389"}


def supplier_filings(s: Store) -> None:
    """The latest 10-K of each parts or materials company that names Ford as a customer (found with the SEC's full-text search)."""
    found: dict[str, dict] = {}
    for k, q in enumerate(('"Ford" "significant customer" automotive', '"Ford Motor Company" "of our net sales"', '"Ford" "largest customers" "General Motors" "Stellantis"', '"Ford Motor Company" "10% or more" customer')):
        for page in (0, 100):
            u = f"https://efts.sec.gov/LATEST/search-index?q={quote(q)}&forms=10-K&dateRange=custom&startdt=2025-01-01&enddt=2026-12-31&from={page}"
            d = _json(s.get(f"suppliers/search-{k}-{page}.json", u, is_json))
            for h in (d or {}).get("hits", {}).get("hits", []):
                x = h["_source"]
                if not set(x.get("sics") or []) & PARTS_SIC or x["ciks"][0] in ("0000037996", "0001467858") or x.get("file_type") != "10-K":
                    continue
                if x["file_date"] > found.get(x["ciks"][0], {}).get("file_date", ""):
                    found[x["ciks"][0]] = {**x, "doc": h["_id"].split(":", 1)[1]}
    for cik, x in sorted(found.items()):
        s.get(f"suppliers/{cik}-{x['file_date']}.html", f"{ARCHIVE}/{int(cik)}/{x['adsh'].replace('-', '')}/{x['doc']}", more={"company": x["display_names"][0], "filed": x["file_date"], "accession": x["adsh"], "sic": x["sics"]})


# ---------------- Wikipedia and Wikidata ----------------
MODEL_PAGES = ["Ford F-Series", "Ford F-Series (fourteenth generation)", "Ford Super Duty", "Ford F-150 Lightning", "Ford Bronco", "Ford Bronco (sixth generation)", "Ford Bronco Sport", "Ford Escape", "Ford Edge", "Ford Explorer", "Ford Expedition",
               "Ford Maverick (2022)", "Ford Ranger", "Ford Ranger (T6)", "Ford Mustang", "Ford Mustang (seventh generation)", "Ford Mustang (sixth generation)", "Ford Mustang Mach-E", "Ford Transit", "Ford Transit Connect", "Ford E-Series", "Ford EcoSport", "Ford Fusion (Americas)", "Ford GT",
               "Lincoln Navigator", "Lincoln Aviator", "Lincoln Corsair", "Lincoln Nautilus", "Lincoln Continental", "Lincoln MKZ"]
PLANT_PAGES = ["List of Ford factories", "Kentucky Truck Assembly", "Louisville Assembly Plant", "Dearborn Truck", "Ford River Rouge complex", "Michigan Assembly Plant", "Flat Rock Assembly Plant", "Chicago Assembly", "Kansas City Assembly Plant", "Ohio Assembly",
               "Oakville Assembly", "Hermosillo Stamping & Assembly", "Cuautitlán Assembly", "BlueOval City", "Rouge Electric Vehicle Center", "Lima Engine", "Cleveland Engine", "Livonia Transmission", "Sharonville Transmission"]
OTHER_PAGES = ["Ford Motor Company", "Lincoln Motor Company", "Jim Farley (businessman)", "Bill Ford", "James Hackett (businessman)", "BlueOval SK", "2023 United Auto Workers strike", "2020–2023 global chip shortage", "Novelis", "Takata Corporation", "Joyson Safety Systems", "Takata airbag recalls",
               "Ford EcoBoost engine", "Ford Modular engine", "Ford Power Stroke engine", "Ford Coyote engine", "Ford Godzilla engine", "List of Ford engines", "Ford Cyclone engine", "Ford–GM 10-speed automatic transmission", "Ford 8F transmission", "List of Ford transmissions", "Tariffs in the second Trump administration", "SK On", "Rivian", "Argo AI", "Ford C2 platform", "Ford CD6 platform", "Ford T platform"]


def wikipedia(s: Store) -> None:
    for group, pages in (("models", MODEL_PAGES), ("plants", PLANT_PAGES), ("other", OTHER_PAGES)):
        for t in pages:
            slug = re.sub(r"[^\w]+", "-", t).strip("-").lower()
            s.get(f"wikipedia/{group}/{slug}.json", f"https://en.wikipedia.org/w/api.php?action=parse&redirects=1&prop=wikitext%7Crevid&format=json&page={quote(t)}", lambda b: b'"wikitext"' in b, {"page": t})


FORD = "wd:Q44294"
SPARQL = {
    "ceos": f"SELECT ?p ?pLabel ?start ?end WHERE {{ {FORD} p:P169 ?st. ?st ps:P169 ?p. OPTIONAL{{?st pq:P580 ?start}} OPTIONAL{{?st pq:P582 ?end}} LABEL }}",
    "board": f"SELECT ?p ?pLabel ?start ?end WHERE {{ {FORD} p:P3320 ?st. ?st ps:P3320 ?p. OPTIONAL{{?st pq:P580 ?start}} OPTIONAL{{?st pq:P582 ?end}} LABEL }}",
    "subsidiaries": f"SELECT ?c ?cLabel ?start ?end WHERE {{ {FORD} p:P355 ?st. ?st ps:P355 ?c. OPTIONAL{{?st pq:P580 ?start}} OPTIONAL{{?st pq:P582 ?end}} LABEL }}",
    "models": f"SELECT ?m ?mLabel ?before ?beforeLabel ?after ?afterLabel ?start ?end WHERE {{ ?m wdt:P176 {FORD}; wdt:P31/wdt:P279* wd:Q3231690. OPTIONAL{{?m wdt:P155 ?before}} OPTIONAL{{?m wdt:P156 ?after}} OPTIONAL{{?m wdt:P571 ?start}} OPTIONAL{{?m wdt:P2669 ?end}} LABEL }}",
    "plants": f"SELECT ?p ?pLabel ?placeLabel ?countryLabel ?coord ?start ?end WHERE {{ ?p wdt:P176|wdt:P127|wdt:P137|wdt:P749 {FORD}; wdt:P31/wdt:P279* wd:Q83405. OPTIONAL{{?p wdt:P131 ?place}} OPTIONAL{{?p wdt:P17 ?country}} OPTIONAL{{?p wdt:P625 ?coord}} OPTIONAL{{?p wdt:P571 ?start}} OPTIONAL{{?p wdt:P576 ?end}} LABEL }}",
}


def wikidata(s: Store) -> None:
    for name, q in SPARQL.items():
        q = q.replace("LABEL }", 'SERVICE wikibase:label{bd:serviceParam wikibase:language "en".} }')
        s.get(f"wikidata/{name}.json", f"https://query.wikidata.org/sparql?format=json&query={quote(q)}", is_json, headers={"Accept": "application/sparql-results+json"})


# ---------------- government and the economy ----------------
def federal_register(s: Store) -> None:
    fields = "&".join(f"fields[]={f}" for f in ("document_number", "title", "type", "abstract", "publication_date", "effective_on", "html_url", "raw_text_url", "agency_names", "docket_ids", "cfr_references"))
    for key, term, since in (("ford", '"Ford Motor Company"', "2021-01-01"), ("auto-tariffs", '"automobile parts" tariff', "2025-01-01"), ("section-232-autos", '"Adjusting Imports of Automobiles"', "2025-01-01"), ("clean-vehicle-credit", '"clean vehicle credit"', "2022-06-01"), ("aluminum-tariffs", '"Adjusting Imports of Aluminum"', "2025-01-01")):
        page = 1
        while True:
            d = _json(s.get(f"federal-register/{key}-{page}.json", f"https://www.federalregister.gov/api/v1/documents.json?per_page=100&page={page}&order=oldest&conditions[term]={quote(term)}&conditions[publication_date][gte]={since}&{fields}", is_json))
            for x in (d or {}).get("results", []):
                if x.get("raw_text_url"):
                    s.get(f"federal-register/text/{x['document_number']}.txt", x["raw_text_url"], more={"title": x["title"], "published": x["publication_date"]})
            if not d or page >= min(d.get("total_pages", 1), 4):
                break
            page += 1


def contracts(s: Store) -> None:
    fields = ["Award ID", "Recipient Name", "Award Amount", "Awarding Agency", "Awarding Sub Agency", "Description", "Start Date", "End Date", "NAICS", "PSC", "Place of Performance State Code"]
    for page in range(1, 41):
        name = f"contracts/page-{page:02d}.json"
        d = _json(s.get(name, "https://api.usaspending.gov/api/v2/search/spending_by_award/", is_json, method="POST",
                        json={"filters": {"recipient_search_text": ["FORD MOTOR"], "award_type_codes": ["A", "B", "C", "D"], "time_period": [{"start_date": f"{SINCE}-01-01", "end_date": "2026-12-31"}]}, "fields": fields, "limit": 100, "page": page, "sort": "Award Amount", "order": "desc"}))
        if not d or not d.get("page_metadata", {}).get("hasNext"):
            break


def factories(s: Store) -> None:
    s.get("factories/epa-tri-ford.json", "https://data.epa.gov/efservice/tri_facility/parent_co_name/CONTAINING/FORD%20MOTOR/rows/0:999/JSON", is_json)


def canada(s: Store) -> None:
    api = "https://data.tc.gc.ca/v1.3/api/eng/vehicle-recall-database"
    for make in ("ford", "lincoln"):
        d = _json(s.get(f"canada/{make}.json", f"{api}/recall/make-name/{make}/year-range/{SINCE - 6}-2027?format=json&limit=5000", is_json))
        nums = {f["Value"]["Literal"] for row in (d or {}).get("ResultSet", []) for f in row if f["Name"] == "Recall number"}
        _each(lambda n: s.get(f"canada/recalls/{n}.json", f"{api}/recall-summary/recall-number/{n}?format=json", is_json), sorted(n for n in nums if n[:4].isdigit() and int(n[:4]) >= SINCE))


def economy(s: Store) -> None:
    ids = ["CUUR0000SETA01", "CUUR0000SETA02", "APU000074714", "CES3133600101", "LNS14000000"]
    s.get("economy/bls.json", "https://api.bls.gov/publicAPI/v2/timeseries/data/", lambda b: b"REQUEST_SUCCEEDED" in b, method="POST", json={"seriesid": ids, "startyear": "2020", "endyear": "2026"})
    for name in ("cc_hist_tc_levels", "cc_hist_mt_levels"):                    # terms of credit: car loan rates; FRED refuses scripts, so the Federal Reserve's own pages are used
        s.get(f"economy/fed-g19-{name}.html", f"https://www.federalreserve.gov/releases/g19/HIST/{name}.html", lambda b: b"<table" in b.lower())
    s.get("economy/fed-g19-current.html", "https://www.federalreserve.gov/releases/g19/current/default.htm", lambda b: b"<table" in b.lower())


def fuel_economy(s: Store) -> None:
    s.get("fuel-economy/vehicles.csv.zip", "https://www.fueleconomy.gov/feg/epadata/vehicles.csv.zip", is_zip)


SOURCES: dict[str, Callable[[Store], None]] = {
    "recall-reports": recall_reports, "flat-files": flat_files, "ratings": ratings, "sec": sec_more, "suppliers": supplier_filings, "wikipedia": wikipedia, "wikidata": wikidata,
    "federal-register": federal_register, "contracts": contracts, "factories": factories, "canada": canada, "economy": economy, "fuel-economy": fuel_economy,
}
AFTER = {"vin-decodes": vin_decodes}                                              # needs the complaint files


def run(only: list[str] | None = None, root: Path | None = None) -> dict:
    s, t0, broken = Store(root), time.time(), {}

    def one(item):
        name, fn = item
        t = time.time()
        try:
            fn(s)
        except Exception as e:
            broken[name] = f"{type(e).__name__}: {str(e)[:200]}"
        s.save()
        print(f"{name}: done in {time.time() - t:.0f}s{' FAILED ' + broken[name] if name in broken else ''}", flush=True)

    wanted = {k: v for k, v in {**SOURCES, **AFTER}.items() if not only or k in only}
    with ThreadPoolExecutor(7) as p:
        list(p.map(one, [(k, v) for k, v in wanted.items() if k in SOURCES]))
    for k in AFTER:
        if k in wanted:
            one((k, wanted[k]))
    (s.root / "failed.json").write_text(json.dumps(s.failed, indent=1), encoding="utf-8")
    per: dict[str, list[int]] = {}
    for n, e in s.files.items():
        c = per.setdefault(n.split("/")[0], [0, 0]); c[0] += 1; c[1] += e["bytes"]
    return {"seconds": round(time.time() - t0), "sources": {k: {"files": c, "mb": round(b / 1e6, 1)} for k, (c, b) in sorted(per.items())}, "broken": broken, "failed": len(s.failed)}
