"""The knowledge graph's agent, in the standard form for Neo4j (Aura Agent, GraphAcademy, LangChain's semantic layer): one tool-calling agent
with a name lookup, parameterised Cypher templates as tools, and a model-written read query as the last resort. The model chooses the tools
from their descriptions; no code reads the question. Built like the SQL agent: `create_agent`, model fallback, at most MAX_MODEL_CALLS requests.

Figures come from the tools' rows, never from the model's text: the answer is built in code from what the tools returned (`kg.answers` for the
templates, `found_from` for a model-written query). Rows that name a real Source become linked findings. With a cutoff the templates apply it and
no query is written (a model-written query cannot be trusted to keep it). The tool calls are cached and replayed without the model.
"""
from __future__ import annotations
import hashlib, json, logging, time
from datetime import date, datetime
from typing import Annotated, Literal

from investigator.agents import factory as ag
from investigator.core import config, limits
from investigator.kg import service as graph
from investigator.services import cache

log = logging.getLogger(__name__)
MAX_MODEL_CALLS = 5
SHOWN = 8                     # rows stated as findings
BRIEF_ROWS = 20               # rows a tool shows the model
KEYLESS = ("source_id", "quote", "locator")       # columns that do not make a row a different answer
PROMPT = """You answer a question from Ford's knowledge graph (Ford and Lincoln models, engines, plants, places, suppliers, vehicle systems, recalls,
NHTSA investigations, owner complaints, events that disrupted Ford, and U.S. tariff and clean vehicle credit rules) by calling tools. You never answer from memory and never state figures yourself.
Answer only the parts the graph holds; other parts of the system answer sales, money and filings, so leave those out. Always call a tool.
Pick the tool whose description matches what the question asks, and pass names as the question gives them (the tools look them up).
Set a filter only when the question states it: no model years, dates or other filters it does not mention.
Examples (each arrow is one reply with its tool calls):
- "Which recalls involve parts from Bosch?" -> list_recalls(suppliers=["Bosch"])
- "Which suppliers did Ford's reports blame for Bronco recalls?" -> recall_blame(models=["Bronco"])
- "Which suppliers had parts in recalls of models built in Ohio?" -> recall_suppliers(plants_or_places=["Ohio"])
- "Where is the Ranger built, and what do owners complain about most on it?" -> plants_and_models(models=["Ranger"]) and complaints(models=["Ranger"])
- "Which recalls cover the 2.7L EcoBoost?" -> list_recalls(engines=["2.7L EcoBoost"])
- "How did the Novelis fire affect Ford?" -> events(events=["Novelis fire"])
Call every tool the question needs, the parts of a question in the same reply. When the results answer every part the graph holds, reply in one short sentence without figures
(the answer is built from the tool results, not from your reply).
{cypher}"""
CYPHER = """Only when no other tool fits: get_schema, then graph_query with one read-only Cypher query (find gives the ids it needs)."""
NO_CYPHER = "The question has a cutoff date, so only the fixed tools are available."
CYPHER_RULES = """MATCH and RETURN only. Use only the labels, relationship types and properties below. Return plain values with short snake_case
column names, one row per answer (DISTINCT, or count() and collect()). When a row comes from one relationship, also return its source_id AS
source_id (for counts collect(l.source_id)[0] AS source_id). Example, suppliers located in a place:
MATCH (c:Company)-[s:SUPPLIED_PART_IN]->(:Recall) MATCH (c)-[:LOCATED_IN]->(:Place {id: 'place:mexico'})
RETURN DISTINCT c.name AS supplier, collect(s.source_id)[0] AS source_id ORDER BY supplier

"""


def _cell(v):
    if isinstance(v, (date, datetime)):
        return v.isoformat()[:10]
    if isinstance(v, list):
        return ", ".join(str(_cell(x)) for x in v)
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False, default=str)
    return v


def _rows_text(rows: list[dict], n: int = 50) -> str:
    if not rows:
        return "(no rows)"
    cols = list(rows[0])
    text = "\n".join([" | ".join(cols), *(" | ".join(str(_cell(r.get(c)))[:120] for c in cols) for r in rows[:n])])
    return text[:8000]


def _brief(found: dict) -> str:
    """What a template shows the model: its headline and the first rows of each table."""
    parts = [found["headline"]]
    for t in found["tables"]:
        parts += [f"{t['title']} ({len(t['rows'])} rows):", _rows_text(t["rows"], BRIEF_ROWS)]
    return "\n".join(parts)[:6000]


def _day(v: str | None) -> date | None:
    return date.fromisoformat(v[:10]) if v else None


# ---------------- what each tool does (shared by the agent and the cache's replay) ----------------
# Each filter: the argument, the kinds of thing its names may be, and how the result states it.
FILTERS = {"models": (("model", "brand"), "models"), "plants_or_places": (("plant", "place"), "plants or places"), "suppliers": (("company",), "suppliers"),
           "companies": (("company",), "companies"), "systems": (("system",), "systems"), "recall_numbers": (("recall",), "recalls"),
           "investigation_numbers": (("investigation",), "investigations"), "engines": (("engine",), "engines"), "events": (("event",), "events"),
           "affected": (("company", "plant", "place", "model", "brand"), "affected"), "rules": (("rule",), "rules"), "countries": (("place",), "countries")}
COUNT = {"none": "recall", "system": "system", "model": "model", "plant": "plant"}


class Unclear(ValueError):
    """A name that matched nothing or several things: the tool did not run, and says which names to give instead."""


def _did(name: str, a: dict) -> str:
    """What a tool did, in words, so the model can see when it was not what the question asked."""
    if name == "list_recalls":
        what = "listed the recalls" if a.get("count_by", "none") == "none" else f"counted the recalls by {a['count_by']}"
    elif name == "recall_suppliers":
        what = "listed the suppliers whose parts were in the recalls (not who was blamed)"
    elif name == "recall_blame":
        who = "plants" if a.get("blamed_kind") == "plant" else "suppliers"
        what = f"listed the recalls Ford's reports blame on {', '.join(a['blamed'])}" if a.get("blamed") else f"listed the {who} Ford's reports name as the cause"
    elif name == "plants_and_models":
        what = "listed which plants built which models"
    elif name == "complaints":
        what = f"counted owner complaints by {a.get('count_by', 'system')}"
    elif name == "engines":
        what = "listed which engines the models are offered with, by model year"
    elif name == "events":
        what = "listed events and what they affected or involved"
    elif name == "rules":
        what = "listed tariff and clean vehicle credit rules, what they change and the countries they name"
    else:
        what = {"investigations": "listed NHTSA investigations", "follow_up_recalls": "listed recalls that follow up earlier ones",
                "supplier_ties": "listed supplier takeovers" if a.get("kind") == "takeover" else "listed suppliers' share of sales to Ford"}[name]
    used = [f"{FILTERS[k][1]} {', '.join(map(str, v))}" for k, v in a.items() if k in FILTERS and v]
    used += [f"model years {', '.join(map(str, a['model_years']))}"] if a.get("model_years") else []
    used += [f"from {a['from_date']}"] if a.get("from_date") else []
    used += [f"to {a['to_date']}"] if a.get("to_date") else []
    return f"Did: {what}" + (f"; filters: {'; '.join(used)}." if used else "; no filters.")


def _ids(conn, a: dict, keys: tuple[str, ...]) -> list[str]:
    ids, problems = [], []
    for k in keys:
        got, bad = graph.resolve(conn, a.get(k), FILTERS[k][0])
        ids += got
        problems += bad
    if problems:
        raise Unclear("; ".join(problems))
    return ids


def _template(conn, name: str, args: dict, cutoff: date | None) -> dict | None:
    a = {k: v for k, v in args.items() if v not in (None, "", [])}
    years, first, last = a.get("model_years"), _day(a.get("from_date")), _day(a.get("to_date"))
    built = ("models", "plants_or_places", "systems", "recall_numbers")
    if name == "list_recalls":
        return graph.template(conn, "recalls", COUNT[a.get("count_by", "none")], _ids(conn, a, (*built, "suppliers", "engines")), cutoff, years, first, last)
    if name == "engines":
        return graph.template(conn, "engines", "engine", _ids(conn, a, ("models", "engines")), cutoff, years)
    if name == "events":
        return graph.template(conn, "events", "event", _ids(conn, a, ("events", "affected")), cutoff, None, first, last)
    if name == "rules":
        return graph.template(conn, "rules", "rule", _ids(conn, a, ("rules", "countries")), cutoff, None, first, last)
    if name == "recall_suppliers":
        return graph.template(conn, "recalls", "company", _ids(conn, a, built), cutoff, years, first, last)
    if name == "recall_blame":
        kind = "plant" if a.get("blamed_kind") == "plant" else "company"
        if a.get("blamed"):                                  # the recalls put down to these suppliers or plants
            ids = _ids(conn, a, ("models", "systems", "recall_numbers")) + _blamed(conn, a["blamed"], kind)
            return graph.template(conn, "recalls", "recall", ids, cutoff, years, first, last, caused=True)
        return graph.template(conn, "recalls", "cause", _ids(conn, a, ("models", "systems", "recall_numbers")), cutoff, years, first, last,
                              caused=True, cause_kind=kind)
    if name == "plants_and_models":
        return graph.template(conn, "builds", "plant", _ids(conn, a, ("models", "plants_or_places")), cutoff, years)
    if name == "complaints":
        return graph.template(conn, "complaints", a.get("count_by", "system"), _ids(conn, a, ("models", "systems", "plants_or_places")), cutoff, years)
    if name == "investigations":
        return graph.template(conn, "investigations", "investigation", _ids(conn, a, ("models", "systems", "recall_numbers", "investigation_numbers")),
                              cutoff, years, first, last)
    if name == "follow_up_recalls":
        return graph.template(conn, "follows", "recall", _ids(conn, a, ("models", "recall_numbers")), cutoff, years, first, last)
    if name == "supplier_ties":
        return graph.template(conn, "shares" if a.get("kind", "share_of_sales") == "share_of_sales" else "takeover", "company",
                              _ids(conn, a, ("companies",)), cutoff)
    raise graph.Refused(f"unknown tool {name}")


def _blamed(conn, names: list[str], kind: str) -> list[str]:
    ids, problems = graph.resolve(conn, names, (kind,))
    if problems:
        raise Unclear("; ".join(problems))
    return ids


Models = Annotated[list[str] | None, "Vehicles asked about, named as in the question (model, family or brand); not the plant that builds them."]
Places = Annotated[list[str] | None, "Only if the question names a plant or place; never a plant from an earlier result."]
Suppliers = Annotated[list[str] | None, "Only if the question names a supplier."]
Systems = Annotated[list[str] | None, "Only if the question names a vehicle system or part (air bags, brakes); an engine by size or name goes in engines."]
Engines = Annotated[list[str] | None, "Only if the question names an engine (2.7L EcoBoost, Power Stroke, 3.5L, Coyote)."]
Recalls = Annotated[list[str] | None, "Only if the question gives recall numbers (24V954)."]
Probes = Annotated[list[str] | None, "Only if the question gives investigation numbers (PE23-013)."]
Years = Annotated[list[int] | None, "Only if the question states model years."]
From = Annotated[str | None, "Only if the question states a period: first day, YYYY-MM-DD."]
To = Annotated[str | None, "Only if the question states a period: last day, YYYY-MM-DD."]


def _tools(conn, seen: dict, cutoff: date | None) -> list:
    from langchain.tools import tool

    def run(name: str, args: dict) -> tuple[str, dict | None]:
        args = {k: v for k, v in args.items() if v not in (None, "", [])}
        did = _did(name, args)
        try:
            got = _template(conn, name, args, cutoff)
        except Unclear as e:
            seen["steps"].append({"tool": name, "args": args, "result": f"unclear: {e}"[:200]})
            return f"Not run: {e}.", None
        except graph.Refused as e:
            seen["steps"].append({"tool": name, "args": args, "result": f"refused: {e}"[:160]})
            return f"Refused: {e}", None
        except Exception as e:
            seen["steps"].append({"tool": name, "args": args, "result": type(e).__name__})
            return f"Error: {type(e).__name__}. Check the arguments and try again.", None
        if not got:
            seen["steps"].append({"tool": name, "args": args, "result": "nothing found"})
            return f"{did}\nNothing was found.", None
        seen["calls"].append({"tool": name, "args": args})
        seen["found"].append(got)
        seen["steps"].append({"tool": name, "args": args, "result": got["headline"][:160]})
        return f"{did}\n{_brief(got)}", got

    @tool(response_format="content_and_artifact")
    def list_recalls(models: Models = None, plants_or_places: Places = None, suppliers: Suppliers = None, systems: Systems = None, engines: Engines = None,
                     recall_numbers: Recalls = None, model_years: Years = None, from_date: From = None, to_date: To = None,
                     count_by: Annotated[Literal["none", "system", "model", "plant"], "none lists the recalls; system, model or plant counts them by that."] = "none"):
        """Ford and Lincoln safety recalls reported to NHTSA since 2021. Lists the recalls that match the filters, with their numbers, dates,
        subjects and vehicles affected, or counts them by vehicle system, model or plant. Use it for questions about which or how many recalls.
        Not for who supplied the recalled parts (recall_suppliers) or who was blamed for them (recall_blame)."""
        return run("list_recalls", {"models": models, "plants_or_places": plants_or_places, "suppliers": suppliers, "systems": systems, "engines": engines,
                                    "recall_numbers": recall_numbers, "model_years": model_years, "from_date": from_date, "to_date": to_date, "count_by": count_by})

    @tool(response_format="content_and_artifact")
    def recall_suppliers(models: Models = None, plants_or_places: Places = None, systems: Systems = None, recall_numbers: Recalls = None,
                         model_years: Years = None, from_date: From = None, to_date: To = None):
        """Which outside suppliers had parts in the recalls that match the filters, and in how many of them. Use it for questions about who
        supplied, made or provided recalled parts. Supplying a part does not mean causing the fault: for who Ford's reports blame, use recall_blame."""
        return run("recall_suppliers", {"models": models, "plants_or_places": plants_or_places, "systems": systems, "recall_numbers": recall_numbers,
                                        "model_years": model_years, "from_date": from_date, "to_date": to_date})

    @tool(response_format="content_and_artifact")
    def recall_blame(blamed_kind: Annotated[Literal["supplier", "plant"], "Whether the question asks about suppliers or plants being blamed."] = "supplier",
                     blamed: Annotated[list[str] | None, "Only when the question names the supplier or plant blamed: then the recalls blamed on it are listed."] = None,
                     models: Models = None, systems: Systems = None, recall_numbers: Recalls = None, model_years: Years = None,
                     from_date: From = None, to_date: To = None):
        """Who Ford's own recall reports name as the cause of a fault, in the reports' own words. Without `blamed` it lists the suppliers (or,
        with blamed_kind plant, the plants) the reports blame for the recalls matching the filters. With `blamed` it lists the recalls blamed on
        those suppliers or plants. Use it for questions about blame, fault or cause; for who merely supplied parts, use recall_suppliers."""
        return run("recall_blame", {"blamed_kind": blamed_kind, "blamed": blamed, "models": models, "systems": systems, "recall_numbers": recall_numbers,
                                    "model_years": model_years, "from_date": from_date, "to_date": to_date})

    @tool(response_format="content_and_artifact")
    def plants_and_models(models: Models = None, plants_or_places: Places = None, model_years: Years = None):
        """Which plants built which Ford and Lincoln models, where those plants are, and for which model years (since model year 2015),
        from NHTSA's vehicle number decoder. Give models to find where they are built, or plants or places to find what is built there.
        Not for recalls or complaints."""
        return run("plants_and_models", {"models": models, "plants_or_places": plants_or_places, "model_years": model_years})

    @tool(response_format="content_and_artifact")
    def complaints(count_by: Annotated[Literal["system", "model", "plant"], "What to count the complaints by: system for what owners complain about."] = "system",
                   models: Models = None, systems: Systems = None, plants_or_places: Places = None, model_years: Years = None):
        """Owner complaints filed with NHTSA on model years 2020 and later, counted by vehicle system, model or plant, with how many mention a
        crash or a fire. Use it for questions about what owners complain about or report. To ask about certain vehicles, filter by models;
        filter by plants or places only when the question names one. The counts are not adjusted for how many vehicles were sold."""
        return run("complaints", {"count_by": count_by, "models": models, "systems": systems, "plants_or_places": plants_or_places, "model_years": model_years})

    @tool(response_format="content_and_artifact")
    def investigations(models: Models = None, systems: Systems = None, recall_numbers: Recalls = None, investigation_numbers: Probes = None,
                       model_years: Years = None, from_date: From = None, to_date: To = None):
        """NHTSA defect investigations of Ford and Lincoln vehicles opened since 2018: what each looked into, when it opened and closed, the
        vehicles it covered and the recalls it led to. Use it for questions about investigations, probes or what NHTSA looked into."""
        return run("investigations", {"models": models, "systems": systems, "recall_numbers": recall_numbers, "investigation_numbers": investigation_numbers,
                                      "model_years": model_years, "from_date": from_date, "to_date": to_date})

    @tool(response_format="content_and_artifact")
    def follow_up_recalls(recall_numbers: Recalls = None, models: Models = None, model_years: Years = None, from_date: From = None, to_date: To = None):
        """Recalls that redo or follow up an earlier recall, usually because the first remedy did not work. Give recall numbers to find what
        followed them, or models to find such recalls for those vehicles."""
        return run("follow_up_recalls", {"recall_numbers": recall_numbers, "models": models, "model_years": model_years, "from_date": from_date, "to_date": to_date})

    @tool(response_format="content_and_artifact")
    def supplier_ties(kind: Annotated[Literal["share_of_sales", "takeover"], "share_of_sales for how much a supplier depends on Ford; takeover for who took over whom."] = "share_of_sales",
                      companies: Annotated[list[str] | None, "Only when the question names companies."] = None):
        """Ties between companies. share_of_sales is how much of a supplier's sales go to Ford, from the supplier's own annual report (only a
        few suppliers state it). takeover is which company took over another, and when."""
        return run("supplier_ties", {"kind": kind, "companies": companies})

    @tool(response_format="content_and_artifact")
    def engines(models: Models = None, engines: Engines = None, model_years: Years = None):
        """Which engines Ford and Lincoln models are offered with, and in which model years (since model year 2015, from NHTSA's vehicle number
        decoder), with how many recalls of those vehicles name the engine. Give models to find their engines, or engines to find the models that
        use them. For the recalls themselves, use list_recalls with engines."""
        return run("engines", {"models": models, "engines": engines, "model_years": model_years})

    @tool(response_format="content_and_artifact")
    def events(events: Annotated[list[str] | None, "Only if the question names an event (UAW strike, Novelis fire, chip shortage)."] = None,
               affected: Annotated[list[str] | None, "Only if the question asks about events touching a company, plant, place or model it names."] = None,
               from_date: From = None, to_date: To = None):
        """Events that disrupted Ford: strikes, supplier fires, shortages, the pandemic shutdowns, tariff costs and changes to joint ventures,
        with what each affected or involved and where it happened, in the words of Ford's filings or Wikipedia. Not for recalls."""
        return run("events", {"events": events, "affected": affected, "from_date": from_date, "to_date": to_date})

    @tool(response_format="content_and_artifact")
    def rules(rules: Annotated[list[str] | None, "Only if the question names a rule (Proclamation 10908, auto tariffs, clean vehicle credit)."] = None,
              countries: Annotated[list[str] | None, "Only if the question asks about rules for imports from a country it names."] = None,
              from_date: From = None, to_date: To = None):
        """U.S. trade and tax rules from the Federal Register: the tariffs on automobiles, automobile parts, aluminum and steel since 2025, the
        deals that change them for the United Kingdom, Japan and South Korea, and the clean vehicle (EV) credit regulations. Shows what each
        covers, when it was signed and published, which rules it changes or carries out, and the countries it names. Not what a tariff cost Ford
        (that is events)."""
        return run("rules", {"rules": rules, "countries": countries, "from_date": from_date, "to_date": to_date})

    @tool
    def find(name: str, kind: Literal["model", "plant", "place", "company", "brand", "system", "recall", "investigation", "engine", "event", "rule"] | None = None) -> str:
        """Looks up things by name or other spelling and returns their ids, kinds and names: the ids a graph_query needs."""
        rows = graph.find(conn, name, kind)
        seen["steps"].append({"tool": "find", "args": {"name": name, "kind": kind}, "result": f"{len(rows)} found"})
        return "\n".join(" | ".join(str(r[k]) for k in ("id", "kind", "name", "detail") if r[k]) for r in rows) or "Nothing has that name."

    @tool
    def get_schema() -> str:
        """The graph's labels, relationship types and properties, and the rules for graph_query. Call it before writing a query."""
        seen["steps"].append({"tool": "get_schema", "args": {}, "result": "schema"})
        return CYPHER_RULES + graph.schema_text()

    @tool(response_format="content_and_artifact")
    def graph_query(query: str, title: str = "", caption: str = ""):
        """The last resort, when no other tool fits: one read-only Cypher query, with a short title and a caption for its rows. Returns the rows.
        If the query is refused or wrong, an error is returned: rewrite it and try again."""
        try:
            got = graph.query(query)
        except Exception as e:
            msg = f"Error: {str(e).splitlines()[0][:300] if str(e) else type(e).__name__}"
            seen["steps"].append({"tool": "graph_query", "cypher": query[:600], "result": msg[:160]})
            return msg, None
        found = {**got, "title": title.strip()[:160], "caption": caption.strip()[:160]}
        extra, unsourced = flaws(got)
        note = ""
        if extra and not seen.get("told"):                 # each problem is sent back once, as the SQL agent's checks do; then the rows are used as they are
            seen["told"] = found["sent_back"] = True
            note = f"\nNote: {extra} of these rows repeat another row's values. Return one row per answer: use DISTINCT, or count() and collect()."
        elif unsourced and not seen.get("told_source"):
            seen["told_source"] = found["sent_back"] = True
            note = ("\nNote: no row names a source. Return the source_id property of the relationship each row comes from (for example l.source_id, "
                    "or collect(l.source_id)[0] when counting), never a node's id.")
        seen["queries"].append(found)
        seen["steps"].append({"tool": "graph_query", "cypher": got["cypher"][:600],
                              "result": f"{len(got['rows'])} rows" + (f"; {extra} repeated" if extra else "") + ("; no source" if unsourced else "")})
        return _rows_text(got["rows"]) + note, found

    fixed = [list_recalls, recall_suppliers, recall_blame, plants_and_models, complaints, investigations, follow_up_recalls, supplier_ties, engines, events, rules]
    return fixed if cutoff else [*fixed, find, get_schema, graph_query]


def prompt(cutoff: date | None) -> str:
    return ag.UNTRUSTED_NOTE + PROMPT.format(cypher=NO_CYPHER if cutoff else CYPHER)


_models = ag.budgeted_models


def _run(ctx, conn, question: str, cutoff: date | None) -> dict:
    from langchain.agents import create_agent
    from langchain.agents.middleware import ModelCallLimitMiddleware, ModelFallbackMiddleware
    from langgraph.errors import GraphRecursionError
    models, budgets = _models(ctx, kind="agent:graph")
    seen: dict = {"calls": [], "found": [], "queries": [], "steps": []}

    middleware = [*([ModelFallbackMiddleware(*models[1:])] if len(models) > 1 else []), ModelCallLimitMiddleware(run_limit=MAX_MODEL_CALLS, exit_behavior="end")]
    agent = create_agent(models[0], _tools(conn, seen, cutoff), system_prompt=prompt(cutoff), middleware=middleware)
    try:
        agent.invoke({"messages": [("user", question)]}, config={"recursion_limit": 4 * MAX_MODEL_CALLS + 6})
    except GraphRecursionError:
        log.info("graph agent: step limit reached")
    except Exception as e:
        if not (seen["found"] or seen["queries"]):
            raise
        log.info("graph agent stopped early (%s); using what it found", e)
    finally:
        ctx.tokens_used += sum(b.spent for b in budgets)
        ctx.understanding.setdefault("graph_agent", {}).update({"steps": seen["steps"], "calls": seen["calls"]})
    return seen


def flaws(got: dict) -> tuple[int, bool]:
    """(rows that repeat another row, whether no row names a real source)."""
    rows = got["rows"]
    return len(rows) - len(distinct(rows)), bool(rows) and not any(str(r.get("source_id") or "") in got["sources"] for r in rows)


def distinct(rows: list[dict]) -> list[dict]:
    """Rows with the same values (apart from their source, quote and locator) count once; the first is kept."""
    seen, out = set(), []
    for r in rows:
        key = repr([(k, _cell(v)) for k, v in r.items() if k not in KEYLESS])
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def found_from(question: str, got: dict) -> dict | None:
    """What a model-written query found, in the shape of a template answer ({headline, tables, findings, notes, path}). None without rows."""
    rows, sources = distinct(got["rows"]), got["sources"]
    if not rows:
        return None
    capped = len(got["rows"]) >= graph.QUERY_ROWS
    cols = [c for c in rows[0] if c not in ("source_id",)]
    table = [{c: _cell(r.get(c)) for c in cols} for r in rows]
    findings, unsourced = [], 0
    for r in rows:
        src = sources.get(str(r.get("source_id") or ""))
        if not src:
            unsourced += 1
            continue
        if len(findings) < SHOWN:
            text = "; ".join(f"{c.replace('_', ' ')}: {_cell(r.get(c))}" for c in cols if c != "quote" and r.get(c) not in (None, "", []))[:400]
            findings.append({"text": text + ".", "status": "measured",
                             "sources": [{"source": src, "locator": str(r.get("locator") or got.get("title") or "record"), "quote": r.get("quote")}]})
    n = len(rows)
    notes = ["These rows come from a query written by the AI model over the connections data; the figures are the data's own."]
    if unsourced == n:
        notes.append("These rows name no source, so they are shown in the table but not stated as findings.")
    elif unsourced:
        notes.append("Rows without a named source are shown in the table but not stated as findings.")
    if capped:
        notes.append(f"The query stopped at {graph.QUERY_ROWS} rows, so there can be more than are shown.")
    head = f"The connections data has at least {n} matching {'row' if n == 1 else 'rows'}; more may exist." if capped else f"The connections data has {n} matching {'row' if n == 1 else 'rows'}."
    if title := " ".join((got.get("title") or "").split()).rstrip(".:"):
        head = f"{title}: {head[0].lower()}{head[1:]}"                     # the subject, so the summary knows what the rows are
    return {"headline": head, "tables": [{"title": got.get("title") or question.strip().rstrip("?"), "rows": table}],
            "findings": findings, "notes": notes, "path": [{"step": "query written by the model", "count": n, "examples": [], "cypher": got["cypher"]}]}


def merge(question: str, seen: dict) -> dict | None:
    """One answer from everything the tools found: the templates' answers in the order they were called, then the last usable query's rows."""
    parts = list(seen["found"])
    good = [q for q in seen["queries"] if q["rows"] and not q.get("sent_back")] or [q for q in seen["queries"] if q["rows"]]
    if good and (q := found_from(question, good[-1])):
        parts.append(q)
    if not parts:
        return None
    out = {"headline": " ".join(p["headline"] for p in parts), "tables": [t for p in parts for t in p["tables"]],
           "findings": [f for p in parts for f in p["findings"]][:2 * SHOWN], "notes": list(dict.fromkeys(n for p in parts for n in p["notes"])),
           "path": [s for p in parts for s in p["path"]]}
    return out


def _replay(conn, question: str, hit: dict, cutoff: date | None) -> dict | None:
    """Runs the cached tool calls again (the data may have changed since); None when one no longer gives an answer."""
    seen: dict = {"calls": [], "found": [], "queries": [], "steps": []}
    for c in hit.get("calls") or []:
        got = _template(conn, c["tool"], c["args"], cutoff)
        if not got:
            return None
        seen["found"].append(got)
    if hit.get("cypher"):
        if cutoff:
            return None
        q = {**graph.query(hit["cypher"]), "title": hit.get("title", ""), "caption": hit.get("caption", "")}
        if not q["rows"] or any(flaws(q)):
            return None
        seen["queries"].append(q)
    return merge(question, seen)


def find(ctx, conn, question: str, cutoff: date | None = None) -> dict | None:
    """The graph's answer ({headline, tables, findings, notes, path}), or None: no model or the model busy (`understanding.graph_agent.skipped`
    says so), the graph unavailable, or nothing found. `conn` (Postgres) is used only for the answer cache."""
    note = ctx.understanding.setdefault("graph_agent", {})
    if not graph.available():
        note["skipped"] = "graph unavailable"
        return None
    tag = hashlib.sha256(prompt(cutoff).encode()).hexdigest()[:8]
    key = cache.make_key("graph", f"agent-{tag}", question, str(cutoff) if cutoff else None, graph.loaded_at(), config.main_model())
    if (hit := cache.get(conn, key)) and (hit.get("calls") or hit.get("cypher")):
        try:
            if got := _replay(conn, question, hit, cutoff):
                note["source"] = "cache"
                return got
        except Exception:
            log.info("cached graph answer could not be replayed", exc_info=True)
    if not ctx.use_model or not config.model_configured():
        note["skipped"] = "model unavailable"
        return None
    note["source"] = "model"
    if not limits.LLM_SLOT.acquire(timeout=max(1.0, ctx.deadline - time.monotonic() - 6) if ctx.deadline else 30.0):
        note["skipped"] = "model busy"
        return None
    try:
        seen = _run(ctx, conn, question, cutoff)
    except Exception as e:
        log.info("graph agent unavailable: %s", e)
        note.update({"skipped": "model unavailable", "error": type(e).__name__})
        return None
    finally:
        limits.LLM_SLOT.release()
    got = merge(question, seen)
    if got:
        good = [q for q in seen["queries"] if q["rows"] and not q.get("sent_back")] or [q for q in seen["queries"] if q["rows"]]
        keep = {"calls": seen["calls"], **({"cypher": good[-1]["cypher"], "title": good[-1]["title"], "caption": good[-1]["caption"]} if good else {})}
        conn.rollback()
        ro = conn.read_only
        conn.read_only = False
        cache.put(conn, key, "graph", "graph", graph.loaded_at(), keep)
        conn.rollback()
        conn.read_only = ro
        note.update({"tools": [c["tool"] for c in seen["calls"]] + (["graph_query"] if good else [])})
    return got
