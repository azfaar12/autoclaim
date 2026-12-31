"""The graph's answers to the agent's template tools: each tool's arguments become an `Ask`, its query runs in `store_neo4j`, and the rows
become a headline, a table, findings with sources and notes. No model is involved here and nothing reads the question: the graph agent
(`agents/graph_agent.py`) chooses the tool and its arguments.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import date

from investigator.kg import store_neo4j

WORD = {"system": "vehicle system", "model": "model", "plant": "plant"}


@dataclass
class Ask:
    kind: str                                   # one of KINDS
    want: str                                   # the kind of thing asked for; "cause" for who or what was at fault
    found: dict[str, list[str]] = field(default_factory=dict)        # kind -> ids named in the question
    said: dict[str, list[str]] = field(default_factory=dict)         # kind -> their names
    model_years: list[int] | None = None
    first: date | None = None
    last: date | None = None
    caused: bool = False


# ---------------- wording ----------------
def _join(xs: list[str]) -> str:
    return "" if not xs else xs[0] if len(xs) == 1 else f"{', '.join(xs[:-1])} and {xs[-1]}"


def _n(k: int, one: str, many: str | None = None) -> str:
    return f"{k:,} {one if k == 1 else many or one + 's'}"


def span(years: list[int] | None) -> str:
    """[2020, 2021, 2023] -> '2020 to 2021, 2023'."""
    runs: list[list[int]] = []
    for y in sorted(years or []):
        if runs and y == runs[-1][1] + 1:
            runs[-1][1] = y
        else:
            runs.append([y, y])
    return ", ".join(str(a) if a == b else f"{a} to {b}" for a, b in runs)


def _about(a: Ask, of: str = "of", company: bool = True) -> str:
    """' of Explorer built in Kentucky about brakes in 2024'."""
    out, years = "", f"model year {span(a.model_years)} " if a.model_years else ""
    built = f" built at {_join(a.said['plant'])}" if a.said.get("plant") else f" built in {_join(a.said['place'])}" if a.said.get("place") else ""
    if a.said.get("recall"):
        return f" numbered {_join([r[7:] for r in a.said['recall']])}"
    if a.said.get("model"):
        out += f" {of} {years}{_join(a.said['model'])}"
    elif years or built or a.said.get("engine"):
        out += f" {of} {years}{'vehicles' if years or a.said.get('engine') else 'models'}"
    if a.said.get("engine"):
        out += f" with the {_join(a.said['engine'])}"
    out += built
    if a.said.get("system"):
        out += f" about {_join([s[0].lower() + s[1:] for s in a.said['system']])}"
    if a.said.get("company") and company:
        out += f" with parts from {_join(a.said['company'])}" if not a.caused else f" that Ford's reports put down to {_join(a.said['company'])}"
    if a.first and a.last:
        out += f" in {a.first.year}" if a.first.year == a.last.year else f" from {a.first.year} to {a.last.year}"
    elif a.first or a.last:
        out += f" since {a.first.year}" if a.first else f" until {a.last.year}"
    return out


BUILT = "A plant is linked to a model year from the vehicle numbers in owners' complaints, when at least three vehicles show it."
BUILT_NOTE = BUILT + " A model can be built at more than one plant, so a recalled vehicle was not necessarily built at the plant named."
SCOPE_NOTE = "Covers Ford and Lincoln recalls reported to NHTSA since January 2021."
COMPLAINT_NOTE = "These are reports from owners, not confirmed defects, for model years 2020 and later. The counts are not adjusted for how many vehicles were sold."


def _result(headline: str, title: str, rows: list[dict], findings: list[dict], notes: list[str], path: list[dict], more: list[dict] | None = None) -> dict:
    return {"headline": headline, "tables": ([{"title": title, "rows": rows}] if rows else []) + (more or []), "findings": findings, "notes": notes, "path": path}


def _find(text: str, sources: list[dict], status: str = "measured") -> dict:
    return {"text": text, "status": status, "sources": sources}


def _nothing(what: str, a: Ask, note: str) -> dict:
    return _result(f"No {what} were found in the loaded data.", "", [], [_find(f"The loaded data holds no {what}.", [], "unsupported")], [note], _steps(a, ("matches", 0, [])))


def _steps(a: Ask, *after: tuple[str, int, list[str]]) -> list[dict]:
    """How the answer was reached: what the question named, then each step with how many things it reached."""
    out = [{"step": f"{kind} named in the question", "count": len(v), "examples": v[:5]} for kind, v in a.said.items() if v]
    return out + [{"step": s, "count": n, "examples": ex[:5]} for s, n, ex in after]


# ---------------- the answers ----------------
KINDS = ("recalls", "builds", "complaints", "investigations", "follows", "shares", "takeover", "engines", "events", "rules")
NO_ENGINE_DATE = "Which engines a model is offered with has no date of its own, so it cannot be limited to what was known by a cutoff."
NO_DATE = "Which plant builds which model has no date of its own, so it cannot be limited to what was known by a cutoff."


class Refused(ValueError):
    """Arguments the tool cannot answer (told to the model, which may try another tool)."""


def ask_for(kind: str, want: str, ids: list[str], model_years: list[int] | None = None, first: date | None = None, last: date | None = None,
            caused: bool = False) -> Ask:
    """The things a tool was given, by kind, with their names; a place stands for the plants in it, a brand for its models, a family for its models."""
    named = store_neo4j.named(ids)
    a = Ask(kind, want, model_years=sorted(set(model_years)) or None if model_years else None, first=first, last=last, caused=caused)
    for i in ids:
        if i not in named:
            raise Refused(f"unknown id {i}: look it up with find first")
        k, name = named[i]
        if k == "place":
            a.found["place"] = list(dict.fromkeys([*a.found.get("place", []), *store_neo4j.plants_in([i])]))
            a.found.setdefault("place_id", []).append(i)
            a.said.setdefault("place", []).append(name)
        elif k in ("brand", "model"):
            a.found["model"] = list(dict.fromkeys([*a.found.get("model", []), *store_neo4j.models_of([i])]))
            a.said.setdefault("model", []).append(f"{name} models" if k == "brand" else name)
        else:
            a.found.setdefault(k, []).append(i)
            a.said.setdefault(k, []).append(name)
    return a


def answer(conn, a: Ask, cutoff: date | None = None, cause_kind: str | None = None) -> dict | None:
    """{headline, tables, findings, notes, path}, or None when the query finds nothing to state. Raises Refused for arguments it cannot answer."""
    if a.kind not in KINDS:
        raise Refused(f"unknown kind {a.kind}")
    if a.kind in ("engines", "events", "rules"):
        if cutoff and a.kind == "engines":
            raise Refused(NO_ENGINE_DATE)
        out = {"engines": _engines, "events": _events, "rules": _rules}[a.kind](conn, a, cutoff)
        if out and cutoff:
            out["notes"].append(f"Only sources dated on or before {cutoff} were used.")
        return out
    plants = sorted({*a.found.get("plant", []), *([] if a.found.get("plant") else a.found.get("place", []))}) or None
    if (a.said.get("place") or a.found.get("plant")) and not plants:
        return _nothing("plants in the places named", a, BUILT_NOTE)
    if cutoff and (a.kind == "builds" or plants or a.want == "plant"):
        raise Refused(NO_DATE)
    at_fault = [*a.found.get("company", []), *(plants or [])] if a.caused else []
    f = {"recalls": a.found.get("recall"), "models": a.found.get("model"), "plants": None if a.caused and a.found.get("plant") else plants, "companies": a.found.get("company"),
         "systems": a.found.get("system"), "engines": a.found.get("engine"), "ids": a.found.get("investigation"), "model_years": a.model_years, "from": a.first, "to": a.last, "cutoff": cutoff,
         "caused": a.caused, "at_fault": (at_fault if a.found.get("company") or a.found.get("plant") else None) or None, "cause_kind": cause_kind if a.want == "cause" else None}
    out = {"recalls": _recalls, "builds": _builds, "complaints": _complaints, "investigations": _investigations, "follows": _follows, "shares": _shares, "takeover": _takeover}[a.kind](conn, a, f)
    if out and cutoff:
        out["notes"].append(f"Only sources dated on or before {cutoff} were used.")
    return out


def _recalls(conn, a: Ask, f: dict) -> dict:
    total, rows = store_neo4j.recalls(conn, a.want, f)
    n = total["recalls"]
    about = _about(a) if not (a.caused and a.found.get("plant")) else f" that Ford's reports put down to {_join(a.said['plant'])}"
    notes = [SCOPE_NOTE] + ([BUILT_NOTE] if f["plants"] or a.want == "plant" else [])
    if not n:
        return _nothing(f"recalls{about}", a, SCOPE_NOTE)
    if not rows:
        return _nothing(f"{'outside suppliers' if a.want == 'company' else 'companies or plants named as the cause'} for the {_n(n, 'recall')}{about}", a, SCOPE_NOTE)
    reports = a.want in ("company", "cause") or bool(f["companies"]) or a.caused
    src = store_neo4j.recall_sources(conn, list(dict.fromkeys(x for r in rows[:8] for x in r["recall_ids"][:3])), reports)

    def cite(r):
        return [src[x] for x in dict.fromkeys(r["recall_ids"][:3]) if x in src]

    lead = [r["name"] for r in rows if r["recalls"] == rows[0]["recalls"]]
    most, each = rows[0]["recalls"], " each" if len(lead) > 1 else ""
    leaders = _join(lead[:3]) if len(lead) <= 3 else f"{len(lead)} of them"
    if a.want == "recall":
        title = "Recalls" + about
        table = [{"recall": r["name"][7:], "received": r["date"], "subject": r["subject"], "models": r["models"] or "parts only", "vehicles_potentially_affected": r["vehicles"]} for r in rows]
        head = f"There {'is' if n == 1 else 'are'} {_n(n, 'recall')}{about}. {'It' if n == 1 else 'The latest'} is {rows[0]['name'][7:]} ({rows[0]['subject']}), received {rows[0]['date']}."
        finds = [_find(f"{r['name']}, received {r['date']}: {r['subject']}. Models: {r['models'] or 'parts only'}. Vehicles potentially affected: {r['vehicles'] or 0:,}.", cite(r)) for r in rows[:8]]
    elif a.want == "company":
        title = "Suppliers with parts in recalls" + about
        table = [{"supplier": r["name"], "recalls": r["recalls"], "parts": ", ".join(dict.fromkeys(p for p in r["parts"] if p)), "latest_recall": r["latest"]} for r in rows]
        head = f"{_n(len(rows), 'outside supplier')} had parts in recalls{about} ({_n(n, 'recall')} in all): " + (f"{leaders} had the most, with {most}{each}." if len(rows) > 3 else f"{_join([r['name'] for r in rows])}.")
        if f["recalls"] and n == 1:
            head = f"{_join([r['name'] for r in rows])} supplied {'the part' if len(rows) == 1 else 'parts'} in {a.said['recall'][0]}."
        finds = [_find(f"{r['name']} supplied parts in {_n(r['recalls'], 'recall')}{about}; the latest was received {r['latest']}.", cite(r)) for r in rows[:8]]
        notes.append("Supplying a recalled part does not mean the supplier caused the fault. Parts Ford lists under its own name are left out.")
    elif a.want == "cause":
        title = "Where Ford's reports say the fault came from"
        named = sum(r["recalls"] for r in rows)
        table = [{"named_as_the_cause": r["name"], "recalls": r["recalls"], "latest_recall": r["latest"]} for r in rows]
        head = f"Ford's reports put {_n(named, 'recall')}{_about(a, company=False)} down to {_n(len(rows), 'named ' + ('plant' if f['cause_kind'] == 'plant' else 'supplier'))}. " + (f"{leaders} {'is' if len(lead) == 1 else 'are'} named most, in {most}{each}." if len(rows) > 3 else f"{'They are' if len(rows) > 1 else 'It is'} {_join([r['name'] for r in rows])}.")
        finds = [_find(f"Ford's report names {r['name']} in {_n(r['recalls'], 'recall')}. The latest says: “{' '.join((r['quote'] or '').split())[:300]}”", cite(r), "attributed_by_company") for r in rows[:8]]
        notes.append("Counts only recalls whose report itself says the supplier or plant was at fault.")
    else:
        word = WORD[a.want]
        title = f"Recalls{about} by {word}"
        table = [{word.replace(" ", "_"): r["name"], "recalls": r["recalls"], "latest_recall": r["latest"], **({"models": r["models"]} if a.want == "plant" else {})} for r in rows]
        head = f"{leaders} {'has' if len(lead) == 1 else 'have'} the most recalls{about}: {most}{each}, out of {n} in total." if len(rows) > 1 else f"{rows[0]['name']} is the only {word} with recalls{about}: {most}."
        finds = [_find(f"{r['name']}: {_n(r['recalls'], 'recall')}{about}; the latest was received {r['latest']}.", cite(r)) for r in rows[:8]]
        notes.append(f"One recall can cover several {word}s, so the rows can add up to more than the total.")
    steps, more = [], []
    if f["plants"]:
        b = store_neo4j.builds(conn, f["plants"], f["models"], a.model_years)
        there, made = sorted({x["plant"] for x in b}), sorted({x["model"] for x in b})
        steps = [("plants", len(there), there), ("models built there", len(made), made)]
        more = [{"title": "Models built there", "rows": _built_rows(b)}] if b else []
    steps += [("recalls of those models in the same model years" if f["plants"] else "recalls", n, [r["name"] for r in rows] if a.want == "recall" else [])]
    steps += [(WORD.get(a.want, "supplier" if a.want == "company" else "named as the cause"), len(rows), [r["name"] for r in rows])] if a.want != "recall" else []
    return _result(head, title, table, finds, notes, _steps(a, *steps), more)


def _built_rows(b: list[dict]) -> list[dict]:
    return [{"plant": x["plant"], "place": ", ".join(p for p in (x["city"], x["area"]) if p), "model": x["model"], "model_years": span(x["years"])} for x in b]


def _builds(conn, a: Ask, f: dict) -> dict:
    b = store_neo4j.builds(conn, f["plants"], f["models"], a.model_years)
    if not b:
        return _nothing(f"plants linked to{_about(a, '')}", a, BUILT_NOTE)
    plants, models = sorted({x["plant"] for x in b}), sorted({x["model"] for x in b})
    years = f" for model year {span(a.model_years)}" if a.model_years else ""
    places = _join([f"{p} ({next(x['city'] for x in b if x['plant'] == p)})" for p in plants]) if len(plants) <= 4 else _n(len(plants), "plant")
    if f["models"]:
        head = f"{_join(models[:8])} {'was' if len(models) == 1 else 'were'} built at {places}{years}."
    else:
        head = f"{_n(len(models), 'Ford or Lincoln model')} {'was' if len(models) == 1 else 'were'} built at {places}{years}: {_join(models[:12]) if len(models) <= 12 else ', '.join(models[:12]) + ' and others'}."
    finds = [_find(f"{x['plant']} in {x['city']} built {x['model']} for model years {span(x['years'])}, seen on {_n(x['vehicles_seen'], 'vehicle')}.",
                   [{"source": x["source"], "locator": f"{x['plant']}, {x['model']}", "quote": None}]) for x in sorted(b, key=lambda x: -x["vehicles_seen"])[:8]]
    notes = [BUILT, "It covers model years 2015 and later. The newest years can still be incomplete."]
    return _result(head, f"Plants and the models they built{years}", _built_rows(b), finds, notes, _steps(a, ("plants", len(plants), plants), ("models", len(models), models)))


def _complaints(conn, a: Ask, f: dict) -> dict:
    n, rows = store_neo4j.complaints(conn, a.want, f)
    about = _about(a, "on")
    if not n:
        return _nothing(f"owner complaints{about}", a, COMPLAINT_NOTE)
    word, src = WORD[a.want], store_neo4j.complaint_source(conn)
    table = [{word.replace(" ", "_"): r["name"], "complaints": r["complaints"], "with_a_crash": r["crashes"], "with_a_fire": r["fires"]} for r in rows]
    head = f"Owners filed {_n(n, 'complaint')}{about}." + (f" {rows[0]['name']} {'is named most' if a.want == 'system' else 'has the most'}: {rows[0]['complaints']:,}." if len(rows) > 1 else "")
    finds = [_find(f"{r['name']}: {_n(r['complaints'], 'complaint')}{about}, {r['crashes']:,} with a crash and {r['fires']:,} with a fire.", [{"source": src, "locator": r["name"], "quote": None}] if src else []) for r in rows[:8]]
    notes = [COMPLAINT_NOTE] + (["One complaint can name several systems, so the rows can add up to more than the total."] if a.want == "system" else []) + ([BUILT_NOTE] if f["plants"] or a.want == "plant" else [])
    return _result(head, f"Owner complaints{about} by {word}", table, finds, notes, _steps(a, ("complaints", n, []), (word, len(rows), [r["name"] for r in rows])))


def _investigations(conn, a: Ask, f: dict) -> dict:
    rows = store_neo4j.investigations(conn, f)
    about = _about(a) if not a.said.get("recall") else f" linked to {_join(a.said['recall'])}"
    note = "Covers NHTSA defect investigations of Ford and Lincoln vehicles opened since 2018."
    if not rows:
        return _nothing(f"investigations{about}", a, note)
    led = [r for r in rows if r["led_to"]]
    table = [{"investigation": r["name"][14:], "opened": r["opened"], "closed": r["closed"] or "open", "subject": r["subject"], "models": r["models"], "led_to": r["led_to"] or "no recall linked"} for r in rows]
    head = f"NHTSA opened {_n(len(rows), 'investigation')}{about}, and {len(led)} led to a recall. The latest is {rows[0]['name'][14:]} ({rows[0]['subject']}), opened {rows[0]['opened']}."
    finds = [_find(f"{r['name']}, opened {r['opened']}, {'closed ' + r['closed'] if r['closed'] else 'still open'}: {r['subject']}. {'Led to ' + r['led_to'] if r['led_to'] else 'No recall is linked to it'}.",
                   [{"source": r["source"], "locator": r["name"], "quote": None}]) for r in [*led, *(r for r in rows if not r["led_to"])][:8]]
    return _result(head, f"Investigations{about}", table, finds, [note], _steps(a, ("investigations", len(rows), [r["name"] for r in rows]), ("led to a recall", len(led), [r["led_to"] for r in led])))


def _follows(conn, a: Ask, f: dict) -> dict:
    named = f["recalls"]
    rows = [r for r in store_neo4j.follow_ups(conn, {**f, "recalls": None}) if not named or r["id"] in named or r["earlier_id"] in named]
    about = f" linked to {_join(a.said['recall'])}" if named else _about(a)
    if not rows:
        return _nothing(f"follow-up recalls{about}", a, SCOPE_NOTE)
    later = list(dict.fromkeys(r["name"] for r in rows))
    table = [{"recall": r["name"][7:], "received": r["date"], "subject": r["subject"], "follows": r["earlier"][7:], "earlier_recall_received": r["earlier_date"]} for r in rows]
    head = f"{_n(len(later), 'recall')}{'' if named else about} {'follows' if len(later) == 1 else 'follow'} up {'an earlier recall' if not named or len(named) > 1 or any(r['id'] in named for r in rows) else a.said['recall'][0]}. The latest is {rows[0]['name'][7:]}, which follows {rows[0]['earlier'][7:]}."
    finds = [_find(f"{r['name']} ({r['date']}) follows up recall {r['earlier'][7:]} ({r['earlier_date']})." + (f" “{r['quote'][:260]}”" if r["quote"] else ""), [{"source": r["source"], "locator": r["locator"], "quote": r["quote"]}]) for r in rows[:8]]
    return _result(head, f"Follow-up recalls{about}", table, finds, [SCOPE_NOTE, "A recall is listed only when its record names the earlier one."], _steps(a, ("follow-up recalls", len(later), later)))


def _shares(conn, a: Ask, f: dict) -> dict | None:
    rows = store_neo4j.between_companies(conn, "supplies", a.found.get("company"), f["cutoff"])
    if not rows:
        return None
    for r in rows:
        r["shares"] = sorted(r["facts"]["share_of_its_sales_pct"].items(), reverse=True)
    rows.sort(key=lambda r: -r["shares"][0][1])
    table = [{"supplier": r["from_name"], "share_of_its_sales_to_ford_pct": r["shares"][0][1], "year": r["shares"][0][0], "earlier_years": ", ".join(f"{y}: {v}%" for y, v in r["shares"][1:])} for r in rows]
    y, v = rows[0]["shares"][0]
    head = f"{rows[0]['from_name']} {'depends on Ford the most among the suppliers that state it' if len(rows) > 1 else 'states how much it sells to Ford'}: Ford was {v}% of its sales in {y}."
    finds = [_find(f"{r['from_name']}: Ford was {r['shares'][0][1]}% of its sales in {r['shares'][0][0]}.", [{"source": r["source"], "locator": "Sales by customer", "quote": r["quote"]}], "attributed_by_company") for r in rows]
    return _result(head, "Ford's share of each supplier's sales", table, finds, ["Covers only listed suppliers whose annual report states Ford's share. Most suppliers do not publish it."],
                   _steps(a, ("suppliers that state Ford's share", len(rows), [r["from_name"] for r in rows])))


def _takeover(conn, a: Ask, f: dict) -> dict | None:
    rows = store_neo4j.between_companies(conn, "took_over", a.found.get("company"), f["cutoff"])
    if not rows:
        return None
    r = rows[0]
    return _result(f"{r['to_name']} was taken over by {r['from_name']} in {r['valid_from'].year}.", "", [], [_find(f"{r['quote']} Completed {r['valid_from']}.", [{"source": r["source"], "locator": "History", "quote": r["quote"]}])],
                   ["Only takeovers needed to read the recall reports are recorded."], _steps(a, ("takeovers", len(rows), [r["from_name"]])))


ENGINE_NOTE = ("Engines come from NHTSA's decoder of vehicle numbers seen in owners' complaints, for model years 2015 and later, grouped into reviewed "
               "engine families. A model is linked to an engine only in the model years the decoder shows it, so rare versions can be missing.")


def _engines(conn, a: Ask, cutoff: date | None) -> dict | None:
    rows = store_neo4j.engines(conn, a.found.get("model"), a.found.get("engine"), a.model_years)
    if not rows:
        return _nothing(f"engines linked to{_about(a, '')}", a, ENGINE_NOTE)
    models, engines = list(dict.fromkeys(r["model"] for r in rows)), list(dict.fromkeys(r["engine"] for r in rows))
    years = f" in model year {span(a.model_years)}" if a.model_years else ""
    table = [{"model": r["model"], "engine": r["engine"], "model_years": span(r["years"]), "recalls_naming_the_engine": len(r["recalls"]),
              "latest_recall": r["recalls"][0][7:] if r["recalls"] else ""} for r in rows]
    if a.found.get("engine") and not a.found.get("model"):
        head = f"{_join(engines)} {'is' if len(engines) == 1 else 'are'} used in {_n(len(models), 'Ford or Lincoln model')}{years}: {_join(models[:12])}{' and others' if len(models) > 12 else ''}."
    else:
        head = f"{_join(models[:6])} {'is' if len(models) == 1 else 'are'} offered with {_n(len(engines), 'engine')}{years}: {_join(engines[:10])}."
    named = [r for r in rows if r["recalls"]]
    if named:
        head += f" Recalls name the engine for {_n(len(named), 'of these pairings', 'of these pairings')}."
    finds = [_find(f"{r['model']} is offered with the {r['engine']} in model years {span(r['years'])}, seen on {_n(r['facts'].get('vehicle_number_patterns', 0), 'decoded vehicle number pattern')}"
                   + (f"; {_n(len(r['recalls']), 'recall')} of those vehicles name the engine, the latest {r['recalls'][0][7:]}." if r["recalls"] else "."),
                   [{"source": r["source"], "locator": f"{r['model']}, {r['engine']}", "quote": None}]) for r in rows[:8]]
    notes = [ENGINE_NOTE, "A recall is counted for an engine only when its summary names the engine size."]
    return _result(head, f"Engines{_about(a)}", table, finds, notes, _steps(a, ("models", len(models), models), ("engines", len(engines), engines)))


EVENT_NOTE = "Covers only events a source links to Ford, its plants, models or suppliers, in the source's own words; the list is not complete."
SAYS = {"affected": "affected", "involved": "involved", "happened_in": "happened in"}


def _status(by_company: bool) -> str:
    """A company's own filing is its account of what happened."""
    return "attributed_by_company" if by_company else "measured"


def _events(conn, a: Ask, cutoff: date | None) -> dict | None:
    things = sorted({*a.found.get("model", []), *a.found.get("plant", []), *a.found.get("company", []), *a.found.get("place_id", []), *a.found.get("place", [])}) or None
    rows = store_neo4j.events(conn, a.found.get("event"), things, a.first, a.last, cutoff)
    about = f" that affected or involved {_join([*a.said.get('company', []), *a.said.get('plant', []), *a.said.get('model', []), *a.said.get('place', [])])}" if things else ""
    if a.first or a.last:
        about += f" between {a.first or 'the start'} and {a.last or 'now'}" if a.first and a.last else f" since {a.first}" if a.first else f" until {a.last}"
    if not rows:
        return _nothing(f"events{about}", a, EVENT_NOTE)
    by: dict[str, dict] = {}
    for r in rows:
        e = by.setdefault(r["id"], {"name": r["name"], "type": r["facts"].get("type"), "started": r["started"], "ended": r["ended"], "precision": r["facts"].get("precision"),
                                    "description": r["facts"].get("description"), "described_in": r["described_in"],
                                    "described_by_company": r["described_by_company"], "links": []})
        e["links"].append(r)

    def when(e):
        d = e["started"]
        p = e["precision"]
        start = d[:4] if p == "year" else f"Q{(int(d[5:7]) - 1) // 3 + 1} {d[:4]}" if p == "quarter" else d[:7] if p == "month" else d
        return start + (f" to {e['ended']}" if e["ended"] and p == "day" else "")

    def names_of(e, rel):
        return ", ".join(dict.fromkeys(x["other"] for x in e["links"] if x["relation"] == rel))

    table = [{"event": e["name"], "kind": e["type"], "when": when(e), "affected": names_of(e, "affected"), "involved": names_of(e, "involved"), "where": names_of(e, "happened_in")} for e in by.values()]
    first = next(iter(by.values()))
    head = f"{_n(len(by), 'event')}{about} {'is' if len(by) == 1 else 'are'} recorded. The latest is the {first['name']} ({when(first)})."
    finds = []
    for e in by.values():
        if e["described_in"] and e["description"]:
            finds.append(_find(f"{e['name']} ({when(e)}): “{e['description'][:300]}”", [{"source": e["described_in"], "locator": e["name"], "quote": e["description"]}], _status(e["described_by_company"])))
        for x in e["links"]:
            if x["relation"] != "happened_in":
                finds.append(_find(f"{e['name']} {SAYS[x['relation']]} {x['other']}: “{(x['quote'] or '')[:300]}”", [{"source": x["source"], "locator": e["name"], "quote": x["quote"]}], _status(x["by_company"])))
    notes = [EVENT_NOTE] + (["Ford's own filings state some of these effects; they are Ford's account."] if any(x["by_company"] for x in rows) else [])
    return _result(head, f"Events{about}", table, finds[:12], notes, _steps(a, ("events", len(by), [e["name"] for e in by.values()])))


RULE_NOTE = ("Covers U.S. tariff proclamations, executive orders and Federal Register rules and notices on automobiles, automobile parts, aluminum "
             "and steel since 2025, and the clean vehicle credit regulations of 2024. A link to an earlier rule or a country is recorded only where the rule's own text says so.")
DOES = {"amends": "changes", "carries_out": "carries out"}


def _rules(conn, a: Ask, cutoff: date | None) -> dict | None:
    rows = store_neo4j.rules(conn, a.found.get("rule"), a.found.get("place_id"), a.first, a.last, cutoff)
    about = f" for {_join(a.said['place'])}" if a.found.get("place_id") else f" on {_join(a.said['rule'])}" if a.said.get("rule") else ""
    if a.first or a.last:
        about += f" published between {a.first or 'the start'} and {a.last or 'now'}" if a.first and a.last else f" published since {a.first}" if a.first else f" published until {a.last}"
    if not rows:
        return _nothing(f"rules{about}", a, RULE_NOTE)
    table = [{"rule": r["name"], "title": r["facts"].get("title"), "kind": r["facts"].get("type"), "signed": r["facts"].get("signed") or "", "published": r["published"],
              "covers": r["facts"].get("covers"), "changes": ", ".join(f"{DOES[c['relation']]} {c['name']}" for c in r["changes"]),
              "changed_later_by": ", ".join(c["name"] for c in r["changed_by"]), "countries": ", ".join(p["name"] for p in r["places"])} for r in rows]
    head = f"{_n(len(rows), 'rule')}{about} {'is' if len(rows) == 1 else 'are'} recorded. The latest is {rows[0]['name']} ({rows[0]['facts'].get('title')}), published {rows[0]['published']}."
    finds = []
    for r in rows[:10]:
        loc = f"{r['name']}, Federal Register document {r['facts'].get('document_number')}"
        text = f"{r['name']} ({r['facts'].get('title')}), published {r['published']}" + (f", signed {r['facts']['signed']}" if r["facts"].get("signed") else "") + f": covers {r['facts'].get('covers')}."
        finds.append(_find(text, [{"source": r["source"], "locator": loc, "quote": None}]))
        for c in r["changes"]:
            finds.append(_find(f"{r['name']} {DOES[c['relation']]} {c['name']}: “{(c['quote'] or '')[:300]}”", [{"source": r["source"], "locator": loc, "quote": c["quote"]}]))
        for p in r["places"]:
            finds.append(_find(f"{r['name']} sets terms for imports from {p['name']}: “{(p['quote'] or '')[:300]}”", [{"source": r["source"], "locator": loc, "quote": p["quote"]}]))
    return _result(head, f"Rules{about}", table, finds[:14], [RULE_NOTE], _steps(a, ("rules", len(rows), [r["name"] for r in rows])))
