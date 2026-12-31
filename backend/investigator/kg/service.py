"""The only way into the graph for the rest of the app: is it on and reachable, the graph agent's tools (find a thing by name, the template
answers, a model-written read query) and what the explorer page shows."""
from __future__ import annotations
import os
from datetime import date

from investigator.kg import answers, names, neo4j_db, ontology, store_neo4j

CypherRejected = neo4j_db.CypherRejected
Refused = answers.Refused
TEMPLATES = answers.KINDS
QUERY_ROWS = 50


def enabled() -> bool:
    """Off unless KNOWLEDGE_GRAPH=1. lib/features.ts reads the same setting for the page and its link."""
    return os.environ.get("KNOWLEDGE_GRAPH", "0").strip() == "1"


def available() -> bool:
    """On, and Neo4j can be asked now (it can be paused, unreachable or being reloaded)."""
    return enabled() and neo4j_db.available()


def loaded_at() -> str:
    """When the graph was last loaded (part of cache keys, so a reload does not serve old answers)."""
    return str((neo4j_db.meta() or {}).get("loaded_at") or "unknown")


def schema_text() -> str:
    """The graph's schema for a model writing Cypher: labels with their properties, and each relationship type with the kinds it joins."""
    labels = ", ".join(k.capitalize() for k in ontology.KINDS)
    rels = "\n".join(f"  (:{a.capitalize()})-[:{r.name.upper()}]->(:{b.capitalize()})   {r.says}" + ("   has years" if r.years else "")
                     for r in ontology.RELATIONS.values() for a, b in r.pairs)
    return f"""Nodes. Every thing has the label Entity and one of: {labels}. Properties: id (like 'model:f-150', 'company:magna'), kind (lower case), name.
  Each fact with a plain value is also a property (dates are Dates); `facts` holds all of them as JSON text, maps included.
  Recall: subject, date, vehicles (vehicles potentially affected), campno (NHTSA campaign number, like '24V954'), cause, summary, ford_number,
    do_not_drive, park_outside, software_update. Investigation: subject, opened, closed, summary. Model may have sales_family.
  Event: type, date (when it started), started, ended, precision, description, source_id. Rule (a Federal Register document): title, type,
    date (published), signed, covers, document_number, source_id. Engine (like 'engine:ecoboost-2-7'): litres (text, like '2.7'), cylinders,
    layout, fuel, family (only when a source names it: EcoBoost, Power Stroke).
  Every thing also has aliases: a list of every lower-case spelling of its name. Find things by name with
    MATCH (m:Model) WHERE any(a IN m.aliases WHERE a CONTAINS 'bronco').
  (:Source {{id, title, publisher, url, published, by_company}}): where a link comes from; by_company is true for the company's own filings.
  (:Complaint {{id, model_id, model_year, received (a Date), systems (a list of System ids), crash, fire, injured, deaths}}),
    with (:Complaint)-[:ABOUT_MODEL]->(:Model) and (:Complaint)-[:ABOUT_SYSTEM]->(:System). Owner complaints to NHTSA since 2020.
Relationships (direction as written). Every one has source_id (the id of a Source), and may have quote, locator, known_on (a Date);
those marked 'has years' have years (a list of model years it holds for):
{rels}
  USES (model years from NHTSA's decoder) and COVERS_ENGINE (the recall's summary names the engine) join models and recalls to engines.
  BUILDS also has vehicles_seen. HAS_COMPLAINTS_ABOUT has complaints, crashes, fires. SUPPLIED_PART_IN has first_part (the part's name) and named_as.
  USES has vehicle_number_patterns. SUPPLIES has share_of_its_sales_pct. Event links have by_company.
  A supplier is a Company with a SUPPLIED_PART_IN link to a recall (about 130 of them). SUPPLIES is narrower: only the few suppliers whose own
  annual report gives Ford's share of their sales, so do not use it to find suppliers. Ford itself is company:ford-motor-company.
Covers Ford and Lincoln: recalls since 2021, NHTSA investigations since 2018, the plants that build each model and its engines since model year 2015,
the suppliers named in recall reports, events linked to Ford by its filings or Wikipedia, and U.S. tariff and clean vehicle credit rules."""


def query(cypher: str) -> dict:
    """A model-written query: planned by the database first (only a read, no LOAD CSV, no procedures), then run in a read transaction with a
    timeout, at most QUERY_ROWS rows. Returns {cypher, rows, sources}: `sources` holds the Source of every `source_id` the rows name.
    Raises CypherRejected or the store's error."""
    checked = cypher.strip().rstrip(";")
    rows = neo4j_db.read_model(checked, limit=QUERY_ROWS)
    ids = sorted({str(r["source_id"]) for r in rows if r.get("source_id")})
    found = neo4j_db.read("MATCH (s:Source) WHERE s.id IN $ids RETURN s.id AS id, s.title AS title, s.publisher AS publisher, s.url AS url, toString(s.published) AS published, s.sha256 AS sha256",
                          {"ids": ids}) if ids else []
    return {"cypher": checked, "rows": rows, "sources": {s["id"]: s for s in found}}


def find(conn, name: str, kind: str | None = None, limit: int = 8) -> list[dict]:
    """Things whose name or other spelling holds `name`: [{id, kind, name, detail}]. Their ids are what the templates take."""
    w = names.norm(name)[:60]
    if len(w) < 2 or (kind and kind not in ontology.KINDS):
        return []
    return [{k: r[k] for k in ("id", "kind", "name", "detail")} for r in store_neo4j.search(conn, w, limit, kind)]


def resolve(conn, wanted: list[str] | None, kinds: tuple[str, ...]) -> tuple[list[str], list[str]]:
    """Names as the question gives them ("F-150", "Kentucky", "Magna", "24V954") to ids, by the reviewed spellings: (ids, problems).
    A name is taken when one thing matches it best (an exact spelling before one it starts with, before one it holds), or when it is the exact
    spelling of several things (a group name such as Super Duty); otherwise the
    candidates are listed in `problems`, so the agent can ask again with the exact name."""
    ids, problems = [], []
    given = {str(n) for n in wanted or [] if ":" in str(n)}
    known = store_neo4j.named(sorted(given)) if given else {}
    for name in wanted or []:
        if str(name) in known and known[str(name)][0] in kinds:     # an id, as find returns it
            ids.append(str(name))
            continue
        w = names.norm(str(name))[:60]
        hits = [r for r in store_neo4j.search(conn, w, 20) if r["kind"] in kinds] if len(w) > 1 else []
        if not hits:
            problems.append(f"nothing called '{name}' among {', '.join(kinds)}")
            continue
        best = [h for h in hits if h["rank"] == hits[0]["rank"]]
        if len(best) == 1 or best[0]["rank"] == 0:              # several things with exactly this spelling: a group name (Super Duty)
            ids += [h["id"] for h in best]
        else:
            problems.append(f"'{name}' matches several things: " + "; ".join(_candidate(h) for h in hits[:8])
                            + ". If the question uses it as a name for all of them, pass all of their names; if it means one, pass that one")
    return list(dict.fromkeys(ids)), problems


def _candidate(h: dict) -> str:
    """'F-250 (model, as F-250 Super Duty)': the name, the kind and, when it differs from the name, the spelling that matched."""
    said = h.get("matched")
    return f"{h['name']} ({h['kind']}" + (f", as {said}" if said and names.norm(said) != names.norm(h["name"]) else "") + ")"


def template(conn, kind: str, want: str, ids: list[str], cutoff: date | None = None, model_years: list[int] | None = None, first: date | None = None,
             last: date | None = None, caused: bool = False, cause_kind: str | None = None) -> dict | None:
    """One template answer ({headline, tables, findings, notes, path}), or None when nothing was found to state. Raises Refused when the
    arguments cannot be answered (an unknown id, or a cutoff on which plant builds what)."""
    return answers.answer(conn, answers.ask_for(kind, want, ids, model_years, first, last, caused), cutoff, cause_kind)


def search(conn, words: str) -> list[dict]:
    w = names.norm(words)[:60]
    if len(w) < 2:
        return []
    return [{"id": r["id"], "kind": r["kind"], "kind_name": ontology.KINDS[r["kind"]], "name": r["name"], "detail": r["detail"], "links": r["links"]} for r in store_neo4j.search(conn, w)]


def entity(conn, entity_id: str) -> dict | None:
    """One thing with its facts and its links counted by kind."""
    e = store_neo4j.entity(conn, entity_id)
    if not e:
        return None
    groups = []
    for g in store_neo4j.link_groups(conn, entity_id):
        r = ontology.RELATIONS[g["relation"]]
        groups.append({"key": f"{g['direction']}.{g['relation']}.{g['kind']}", "says": r.says if g["direction"] == "out" else r.back,
                       "kind": g["kind"], "kind_name": ontology.KINDS[g["kind"]], "count": g["n"], "first": g["first"]})
    order = list(ontology.RELATIONS)
    groups.sort(key=lambda g: order.index(g["key"].split(".")[1]))
    return {"id": e["id"], "kind": e["kind"], "kind_name": ontology.KINDS[e["kind"]], "name": e["name"], "facts": e["facts"], "groups": groups}


def links(conn, entity_id: str, group: str, page: int = 1) -> dict | None:
    """One group of links, a page at a time. None when the ontology has no such group."""
    parts = group.split(".")
    if len(parts) != 3 or parts[0] not in ("in", "out") or parts[1] not in ontology.RELATIONS or parts[2] not in ontology.KINDS:
        return None
    direction, relation, kind = parts
    items = [{"id": r["other_id"], "link": r["id"], "kind": r["kind"], "name": r["name"], "detail": r["detail"], "years": answers.span(r["years"]) or None, "from": r["valid_from"], "known_on": r["known_on"],
              "facts": r["facts"], "quote": r["quote"], "locator": r["locator"], "source": {k: r["source"][k] for k in ("title", "publisher", "url", "published")}}
             for r in store_neo4j.links(conn, entity_id, relation, direction, kind, page)]
    return {"page": page, "page_size": store_neo4j.PAGE, "items": items}
