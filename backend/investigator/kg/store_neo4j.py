"""Every query on the graph in Neo4j: the same functions and row shapes as `store.py` (Postgres), in Cypher. Fixed text and parameters only: nothing
from a question or a request is put into a query. Relationship types come from the ontology, never from input. `conn` is accepted and ignored,
so `ask.py` and `service.py` call either store the same way.

Model years: a plant counts for a model only in the model years it built it, `any(y IN b.years WHERE y IN a.years)` (Postgres: `b.years && a.years`).
"""
from __future__ import annotations
import json

from investigator.kg import ontology
from investigator.kg.neo4j_db import read

PAGE = 20
FORD = "company:ford-motor-company"
SOURCE = "{id: s.id, title: s.title, publisher: s.publisher, url: s.url, published: toString(s.published), sha256: s.sha256}"      # dates as text, as the Postgres store gives them
RANK = "coalesce(l.complaints, l.vehicles_seen, 0) DESC, l.known_on IS NULL, l.known_on DESC"      # Postgres: desc, then known_on desc nulls last


def rel(relation: str) -> str:
    """A relationship type from the ontology (types cannot be parameters in Cypher)."""
    if relation not in ontology.RELATIONS:
        raise ValueError(f"relation not in the ontology: {relation}")
    return relation.upper()


def _facts(v) -> dict:
    return json.loads(v) if isinstance(v, str) else (v or {})


def _names(v: list | None) -> str | None:
    """string_agg(distinct name, ', ' order by name)."""
    return ", ".join(sorted(set(v))) if v else None


# ---------------- the explorer page and the agent's lookup ----------------
def search(conn, words: str, limit: int = 12, kind: str | None = None) -> list[dict]:
    """Things whose name or other spelling is, starts with or holds the words (lower case), optionally of one kind, with the spelling that matched best."""
    return read("""
        MATCH (e:Entity) WHERE ($k IS NULL OR e.kind = $k) AND any(a IN e.aliases WHERE a CONTAINS $w)
        UNWIND range(0, size(e.aliases) - 1) AS i
        WITH e, e.aliases[i] AS a, e.spellings[i] AS s WHERE a CONTAINS $w
        WITH e, a, s, CASE WHEN a = $w THEN 0 WHEN a STARTS WITH $w THEN 1 ELSE 2 END AS r ORDER BY r, size(a)
        WITH e, min(r) AS rank, head(collect(s)) AS matched
        RETURN e.id AS id, e.kind AS kind, e.name AS name, e.subject AS detail, rank, matched, COUNT { (e)--(:Entity) } AS links
        ORDER BY rank, links DESC, toLower(name), name LIMIT $n""", {"w": words, "n": limit, "k": kind})


def named(ids: list[str]) -> dict[str, tuple[str, str]]:
    """id -> (kind, name) for the ids that exist."""
    return {r["id"]: (r["kind"], r["name"]) for r in read("MATCH (e:Entity) WHERE e.id IN $i RETURN e.id AS id, e.kind AS kind, e.name AS name", {"i": ids})} if ids else {}


def plants_in(place_ids: list[str]) -> list[str]:
    """The plants in a place, or in a place inside it (a city in a state in a country)."""
    return [r["id"] for r in read("""MATCH (p:Plant)-[:LOCATED_IN]->(:Place)-[:PART_OF*0..3]->(x:Place) WHERE x.id IN $i
                                     RETURN DISTINCT p.id AS id ORDER BY id""", {"i": place_ids})]


def models_of(ids: list[str]) -> list[str]:
    """A model, the models that are part of it (the F-Series and its trucks), or a brand's models."""
    return [r["id"] for r in read("""MATCH (m:Model) WHERE m.id IN $i OR EXISTS { (m)-[:VARIANT_OF|SOLD_UNDER]->(x) WHERE x.id IN $i }
                                     RETURN DISTINCT m.id AS id ORDER BY id""", {"i": ids})]


def entity(conn, entity_id: str) -> dict | None:
    rows = read("MATCH (e:Entity {id: $i}) RETURN e.id AS id, e.kind AS kind, e.name AS name, e.facts AS facts", {"i": entity_id})
    if not rows:
        return None
    return {**rows[0], "facts": _facts(rows[0]["facts"])}


def link_groups(conn, entity_id: str, shown: int = 6) -> list[dict]:
    """The links of one thing counted by relation, direction and kind, each with the first few names in the order of the full list."""
    return read(f"""
        MATCH (e:Entity {{id: $i}})-[l]-(o:Entity)
        WITH l, o, CASE WHEN startNode(l) = e THEN 'out' ELSE 'in' END AS direction
        ORDER BY {RANK}, toLower(o.name), o.name, l.id
        WITH toLower(type(l)) AS relation, direction, o.kind AS kind, collect({{id: o.id, name: o.name}}) AS everyone
        RETURN relation, direction, kind, size(everyone) AS n, everyone[0..$n] AS first""", {"i": entity_id, "n": shown})


def links(conn, entity_id: str, relation: str, direction: str, kind: str, page: int) -> list[dict]:
    pattern = f"(e:Entity {{id: $i}})-[l:{rel(relation)}]->(o:Entity {{kind: $k}})" if direction == "out" else f"(e:Entity {{id: $i}})<-[l:{rel(relation)}]-(o:Entity {{kind: $k}})"
    rows = read(f"""
        MATCH {pattern} MATCH (s:Source {{id: l.source_id}})
        RETURN l.id AS id, o.id AS other_id, o.kind AS kind, o.name AS name, o.subject AS detail, l.years AS years, l.valid_from AS valid_from, l.valid_to AS valid_to,
               l.known_on AS known_on, l.facts AS facts, l.locator AS locator, l.quote AS quote, {SOURCE} AS source
        ORDER BY {RANK}, toLower(name), name, id SKIP $skip LIMIT $n""", {"i": entity_id, "k": kind, "n": PAGE, "skip": (page - 1) * PAGE})
    return [{**r, "facts": _facts(r["facts"])} for r in rows]


# ---------------- questions ----------------
# The recalls a question is about, one row per recall and affected model (the model is null for a parts-only recall). A filter that is null is not used.
HITS = """
    MATCH (r:Recall)
    WHERE ($recalls IS NULL OR r.id IN $recalls)
      AND ($from IS NULL OR r.date >= $from) AND ($to IS NULL OR r.date <= $to) AND ($cutoff IS NULL OR r.date <= $cutoff)
      AND ($systems IS NULL OR EXISTS { MATCH (r)-[:CONCERNS]->(y) WHERE y.id IN $systems })
      AND ($engines IS NULL OR EXISTS { MATCH (r)-[:COVERS_ENGINE]->(e) WHERE e.id IN $engines })
      AND ($companies IS NULL OR $caused OR EXISTS { MATCH (c)-[p:SUPPLIED_PART_IN]->(r) WHERE c.id IN $companies AND ($cutoff IS NULL OR p.known_on <= $cutoff) })
      AND (NOT $caused OR EXISTS { MATCH (r)-[p:CAUSED_BY]->(x) WHERE ($at_fault IS NULL OR x.id IN $at_fault) AND ($cutoff IS NULL OR p.known_on <= $cutoff) })
    OPTIONAL MATCH (r)-[a:AFFECTS]->(m:Model)
    WITH r, a, m
    WHERE ($models IS NULL OR (m IS NOT NULL AND m.id IN $models))
      AND ($model_years IS NULL OR (a IS NOT NULL AND any(y IN a.years WHERE y IN $model_years)))
      AND ($plants IS NULL OR (m IS NOT NULL AND EXISTS { MATCH (p:Plant)-[b:BUILDS]->(m) WHERE p.id IN $plants AND any(y IN b.years WHERE y IN a.years)
                                                          AND ($model_years IS NULL OR any(y IN b.years WHERE y IN $model_years)) }))
    WITH r, m, a.years AS years
"""

WANTED = {
    "recall": """WITH r, collect(DISTINCT m.name) AS models
                 RETURN r.id AS id, r.name AS name, r.subject AS subject, toString(r.date) AS date, r.vehicles AS vehicles, 1 AS recalls, [r.id] AS recall_ids, models
                 ORDER BY date DESC, id DESC LIMIT $n""",
    "company": """WITH DISTINCT r
                  MATCH (c:Company)-[l:SUPPLIED_PART_IN]->(r) WHERE ($cutoff IS NULL OR l.known_on <= $cutoff) AND c.id <> $ford
                  WITH c, r, l ORDER BY r.date DESC, r.id DESC
                  WITH c, count(DISTINCT r) AS recalls, max(r.date) AS latest, collect(r.id) AS recall_ids, collect(coalesce(l.first_part, '')) AS parts
                  RETURN c.id AS id, c.name AS name, recalls, toString(latest) AS latest, recall_ids, parts[0..3] AS parts
                  ORDER BY recalls DESC, latest DESC, toLower(name), name LIMIT $n""",
    "cause": """WITH DISTINCT r
                MATCH (r)-[l:CAUSED_BY]->(c:Entity) WHERE ($cutoff IS NULL OR l.known_on <= $cutoff) AND ($at_fault IS NULL OR c.id IN $at_fault) AND ($cause_kind IS NULL OR c.kind = $cause_kind)
                WITH c, r, l ORDER BY r.date DESC, r.id DESC
                WITH c, count(DISTINCT r) AS recalls, max(r.date) AS latest, collect(r.id) AS recall_ids, collect(l.quote) AS quotes
                RETURN c.id AS id, c.name AS name, recalls, toString(latest) AS latest, recall_ids, quotes[0] AS quote
                ORDER BY recalls DESC, latest DESC, toLower(name), name LIMIT $n""",
    "system": """WITH DISTINCT r
                 MATCH (r)-[:CONCERNS]->(y:System)
                 WITH y, r ORDER BY r.date DESC, r.id DESC
                 WITH y, count(DISTINCT r) AS recalls, max(r.date) AS latest, collect(r.id) AS recall_ids
                 RETURN y.id AS id, y.name AS name, recalls, toString(latest) AS latest, recall_ids ORDER BY recalls DESC, toLower(name), name LIMIT $n""",
    "model": """WITH r, m WHERE m IS NOT NULL
                WITH m, r ORDER BY r.date DESC, r.id DESC
                WITH m, count(DISTINCT r) AS recalls, max(r.date) AS latest, collect(r.id) AS recall_ids
                RETURN m.id AS id, m.name AS name, recalls, toString(latest) AS latest, recall_ids ORDER BY recalls DESC, toLower(name), name LIMIT $n""",
    "plant": """WITH r, m, years WHERE m IS NOT NULL
                MATCH (p:Plant)-[b:BUILDS]->(m)
                WHERE any(y IN b.years WHERE y IN years) AND ($model_years IS NULL OR any(y IN b.years WHERE y IN $model_years)) AND ($plants IS NULL OR p.id IN $plants)
                WITH p, r, m ORDER BY r.date DESC, r.id DESC
                WITH p, count(DISTINCT r) AS recalls, max(r.date) AS latest, collect(r.id) AS recall_ids, collect(DISTINCT m.name) AS models
                RETURN p.id AS id, p.name AS name, recalls, toString(latest) AS latest, recall_ids, models ORDER BY recalls DESC, toLower(name), name LIMIT $n""",
}
TOTALS = "RETURN count(DISTINCT r) AS recalls, count(DISTINCT m) AS models"


def _args(f: dict, **more) -> dict:
    keys = ("recalls", "models", "plants", "companies", "systems", "engines", "model_years", "from", "to", "cutoff", "caused", "at_fault", "cause_kind", "ids")
    return {**{k: f.get(k) for k in keys}, "caused": bool(f.get("caused")), "ford": FORD, **more}


def recalls(conn, want: str, f: dict, limit: int = 60) -> tuple[dict, list[dict]]:
    args = _args(f, n=limit)
    rows = read(HITS + WANTED[want], args)
    for r in rows:
        if "models" in r:
            r["models"] = _names(r["models"])
    return read(HITS + TOTALS, args)[0], rows


def recall_sources(conn, recall_ids: list[str], reports: bool) -> dict[str, dict]:
    """Where a reader can check each recall: NHTSA's record, or Ford's own report when the supplier or the cause is the point."""
    rows = read(f"""
        MATCH (x:Recall)-[l:CAUSED_BY|SUPPLIED_PART_IN|AFFECTS|CONCERNS]-() WHERE x.id IN $r
        WITH x, l, CASE WHEN type(l) = 'CAUSED_BY' AND startNode(l) = x AND $reports THEN 0
                        WHEN type(l) = 'SUPPLIED_PART_IN' AND endNode(l) = x AND $reports THEN 1
                        WHEN type(l) IN ['AFFECTS', 'CONCERNS'] AND startNode(l) = x THEN 2 END AS o
        WHERE o IS NOT NULL
        MATCH (s:Source {{id: l.source_id}})
        RETURN x.id AS recall, o, l.id AS link, l.locator AS locator, l.quote AS quote, {SOURCE} AS source ORDER BY recall, o, link""", {"r": recall_ids, "reports": reports})
    out: dict[str, dict] = {}
    for r in rows:
        out.setdefault(r["recall"], {"source": r["source"], "locator": r["locator"], "quote": r["quote"]})
    return out


def builds(conn, plants: list[str] | None, models: list[str] | None, model_years: list[int] | None) -> list[dict]:
    return read(f"""
        MATCH (p:Plant)-[l:BUILDS]->(m:Model)
        WHERE ($p IS NULL OR p.id IN $p) AND ($m IS NULL OR m.id IN $m) AND ($y IS NULL OR any(x IN l.years WHERE x IN $y))
        MATCH (s:Source {{id: l.source_id}})
        RETURN p.name AS plant, m.name AS model, l.years AS years, l.vehicles_seen AS vehicles_seen, {SOURCE} AS source,
               COLLECT {{ MATCH (p)-[:LOCATED_IN]->(c:Place) RETURN c.name ORDER BY c.name }}[0] AS city,
               COLLECT {{ MATCH (p)-[:LOCATED_IN]->(:Place)-[:PART_OF]->(a:Place) RETURN a.name ORDER BY a.name }}[0] AS area
        ORDER BY toLower(plant), plant, toLower(model), model""", {"p": plants, "m": models, "y": model_years})


COMPLAINTS = """
    MATCH (c:Complaint)
    WHERE ($models IS NULL OR c.model_id IN $models) AND ($systems IS NULL OR any(x IN c.systems WHERE x IN $systems))
      AND ($model_years IS NULL OR c.model_year IN $model_years)
      AND ($from IS NULL OR c.received >= $from) AND ($to IS NULL OR c.received <= $to) AND ($cutoff IS NULL OR c.received <= $cutoff)
      AND ($plants IS NULL OR EXISTS { MATCH (p:Plant)-[b:BUILDS]->(:Model {id: c.model_id}) WHERE p.id IN $plants AND c.model_year IN b.years })
"""
COUNTS = "count(c) AS complaints, count(CASE WHEN c.crash THEN 1 END) AS crashes, count(CASE WHEN c.fire THEN 1 END) AS fires"
COMPLAINTS_BY = {
    "system": f"UNWIND c.systems AS sid MATCH (y:System {{id: sid}}) WITH y, c RETURN y.id AS id, y.name AS name, {COUNTS} ORDER BY complaints DESC, toLower(name), name LIMIT $n",
    "model": f"MATCH (m:Model {{id: c.model_id}}) WITH m, c RETURN m.id AS id, m.name AS name, {COUNTS} ORDER BY complaints DESC, toLower(name), name LIMIT $n",
    "plant": f"""MATCH (p:Plant)-[b:BUILDS]->(:Model {{id: c.model_id}}) WHERE c.model_year IN b.years AND ($plants IS NULL OR p.id IN $plants)
                 WITH p, c RETURN p.id AS id, p.name AS name, {COUNTS} ORDER BY complaints DESC, toLower(name), name LIMIT $n""",
}


def complaints(conn, by: str, f: dict, limit: int = 25) -> tuple[int, list[dict]]:
    args = _args(f, n=limit)
    return read(COMPLAINTS + "RETURN count(c) AS n", args)[0]["n"], read(COMPLAINTS + COMPLAINTS_BY[by], args)


def complaint_source(conn) -> dict | None:
    rows = read(f"MATCH ()-[l:HAS_COMPLAINTS_ABOUT]->() WITH l ORDER BY l.id LIMIT 1 MATCH (s:Source {{id: l.source_id}}) RETURN {SOURCE} AS source")
    return rows[0]["source"] if rows else None


def investigations(conn, f: dict) -> list[dict]:
    rows = read(f"""
        MATCH (i:Investigation)
        WHERE ($ids IS NULL OR i.id IN $ids) AND ($cutoff IS NULL OR i.opened <= $cutoff)
          AND ($from IS NULL OR i.opened >= $from) AND ($to IS NULL OR i.opened <= $to)
          AND (($models IS NULL AND $model_years IS NULL) OR EXISTS {{ MATCH (i)-[l:LOOKS_INTO]->(m)
                WHERE ($models IS NULL OR m.id IN $models) AND ($model_years IS NULL OR any(y IN l.years WHERE y IN $model_years)) }})
          AND ($systems IS NULL OR EXISTS {{ MATCH (i)-[:CONCERNS]->(y) WHERE y.id IN $systems }})
          AND ($recalls IS NULL OR EXISTS {{ MATCH (i)-[:LED_TO|REVIEWED]->(r) WHERE r.id IN $recalls }})
          AND ($plants IS NULL OR EXISTS {{ MATCH (i)-[l:LOOKS_INTO]->(m)<-[b:BUILDS]-(p) WHERE p.id IN $plants AND any(y IN b.years WHERE y IN l.years) }})
        RETURN i.id AS id, i.name AS name, i.subject AS subject, toString(i.opened) AS opened, toString(i.closed) AS closed,
               COLLECT {{ MATCH (i)-[:LOOKS_INTO]->(m) RETURN m.name }} AS models,
               COLLECT {{ MATCH (i)-[l:LED_TO]->(r) WHERE $cutoff IS NULL OR l.known_on <= $cutoff RETURN r.name }} AS led_to,
               COLLECT {{ MATCH (i)-[l]->() WITH l ORDER BY l.id MATCH (s:Source {{id: l.source_id}}) RETURN {SOURCE} }}[0] AS source
        ORDER BY i.opened DESC, i.id""", _args(f))
    for r in rows:
        r["models"], r["led_to"] = _names(r["models"]), _names(r["led_to"])
    return rows


def follow_ups(conn, f: dict) -> list[dict]:
    """Recalls that redo or follow an earlier one."""
    return read(HITS + f"""WITH DISTINCT r
        MATCH (r)-[l:FOLLOWS]->(e:Entity) MATCH (s:Source {{id: l.source_id}})
        RETURN r.id AS id, r.name AS name, r.subject AS subject, toString(r.date) AS date, e.id AS earlier_id, e.name AS earlier, toString(e.date) AS earlier_date,
               l.quote AS quote, l.locator AS locator, {SOURCE} AS source
        ORDER BY date DESC, id""", _args(f))


def between_companies(conn, relation: str, companies: list[str] | None, cutoff) -> list[dict]:
    rows = read(f"""
        MATCH (a:Entity)-[l:{rel(relation)}]->(b:Entity) WHERE ($c IS NULL OR a.id IN $c OR b.id IN $c) AND ($cutoff IS NULL OR coalesce(l.known_on, l.valid_from) <= $cutoff)
        MATCH (s:Source {{id: l.source_id}})
        RETURN a.name AS from_name, b.name AS to_name, l.facts AS facts, l.valid_from AS valid_from, l.quote AS quote, l.locator AS locator, {SOURCE} AS source
        ORDER BY toLower(from_name), from_name""", {"c": companies, "cutoff": cutoff})
    return [{**r, "facts": _facts(r["facts"])} for r in rows]


def engines(conn, models: list[str] | None, engines: list[str] | None, model_years: list[int] | None) -> list[dict]:
    """Which engine each model is offered with, in which model years, and how many recalls of those models in those years name the engine."""
    rows = read(f"""
        MATCH (m:Model)-[l:USES]->(e:Engine)
        WHERE ($m IS NULL OR m.id IN $m) AND ($e IS NULL OR e.id IN $e) AND ($y IS NULL OR any(x IN l.years WHERE x IN $y))
        MATCH (s:Source {{id: l.source_id}})
        RETURN m.name AS model, e.id AS engine_id, e.name AS engine, e.facts AS engine_facts, l.years AS years, l.facts AS facts, {SOURCE} AS source,
               COLLECT {{ MATCH (r:Recall)-[:COVERS_ENGINE]->(e) WHERE EXISTS {{ MATCH (r)-[a:AFFECTS]->(m) WHERE any(y IN a.years WHERE y IN l.years) }}
                          RETURN r.name ORDER BY r.date DESC }} AS recalls
        ORDER BY toLower(model), model, toLower(engine)""", {"m": models, "e": engines, "y": model_years})
    return [{**r, "facts": _facts(r["facts"]), "engine_facts": _facts(r["engine_facts"])} for r in rows]


def events(conn, events: list[str] | None, things: list[str] | None, first, last, cutoff) -> list[dict]:
    """Events and every link they have (what they affected or involved, where they happened), each with its quote and source. An event
    counts for a period when it overlaps it."""
    rows = read(f"""
        MATCH (v:Event)
        WHERE ($ev IS NULL OR v.id IN $ev) AND ($from IS NULL OR coalesce(v.ended, v.date) >= $from) AND ($to IS NULL OR v.date <= $to)
          AND ($cutoff IS NULL OR v.date <= $cutoff)
          AND ($things IS NULL OR EXISTS {{ MATCH (v)-[l]->(x) WHERE x.id IN $things AND ($cutoff IS NULL OR l.known_on <= $cutoff) }})
        MATCH (v)-[l]->(o:Entity) WHERE $cutoff IS NULL OR l.known_on <= $cutoff
        MATCH (s:Source {{id: l.source_id}})
        OPTIONAL MATCH (d:Source {{id: v.source_id}})
        RETURN v.id AS id, v.name AS name, v.facts AS facts, toString(v.date) AS started, toString(v.ended) AS ended, toLower(type(l)) AS relation,
               o.id AS other_id, o.name AS other, o.kind AS kind, l.quote AS quote, coalesce(l.by_company, false) AS by_company, {SOURCE} AS source,
               coalesce(d.by_company, false) AS described_by_company,
               CASE WHEN d IS NULL THEN null ELSE {{id: d.id, title: d.title, publisher: d.publisher, url: d.url, published: toString(d.published), sha256: d.sha256}} END AS described_in
        ORDER BY v.date DESC, v.id, relation, toLower(other)""", {"ev": events, "things": things, "from": first, "to": last, "cutoff": cutoff})
    return [{**r, "facts": _facts(r["facts"])} for r in rows]


def rules(conn, rules: list[str] | None, places: list[str] | None, first, last, cutoff) -> list[dict]:
    """Federal Register rules, newest first, with what each changes or carries out, what changed it later, and the places it names. Naming a
    rule also brings the rules that change or carry it out."""
    rows = read(f"""
        MATCH (r:Rule)
        WHERE ($r IS NULL OR r.id IN $r OR EXISTS {{ MATCH (r)-[:AMENDS|CARRIES_OUT]->(x) WHERE x.id IN $r }})
          AND ($p IS NULL OR EXISTS {{ MATCH (r)-[:APPLIES_TO]->(x) WHERE x.id IN $p }})
          AND ($from IS NULL OR r.date >= $from) AND ($to IS NULL OR r.date <= $to) AND ($cutoff IS NULL OR r.date <= $cutoff)
        MATCH (s:Source {{id: r.source_id}})
        RETURN r.id AS id, r.name AS name, r.facts AS facts, toString(r.date) AS published, {SOURCE} AS source,
               COLLECT {{ MATCH (r)-[l:AMENDS|CARRIES_OUT]->(x) RETURN {{relation: toLower(type(l)), name: x.name, quote: l.quote}} }} AS changes,
               COLLECT {{ MATCH (r)<-[l:AMENDS|CARRIES_OUT]-(x) WHERE $cutoff IS NULL OR x.date <= $cutoff RETURN {{relation: toLower(type(l)), name: x.name}} }} AS changed_by,
               COLLECT {{ MATCH (r)-[l:APPLIES_TO]->(x) RETURN {{name: x.name, quote: l.quote}} }} AS places
        ORDER BY r.date DESC, r.id""", {"r": rules, "p": places, "from": first, "to": last, "cutoff": cutoff})
    return [{**r, "facts": _facts(r["facts"])} for r in rows]
