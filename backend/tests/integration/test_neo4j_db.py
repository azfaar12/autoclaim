"""The knowledge graph on Neo4j AuraDB: reads cannot write, slow reads stop, an unreachable server leaves
the graph unavailable, the read guard refuses what reaches outside, and the graph agent with a scripted model (no live model). Skipped without the Neo4j settings or a loaded graph."""
import time

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from investigator.agents import factory as ag, graph_agent
from investigator.db import connection as db
from investigator.kg import load, neo4j_db, service
from investigator.services import cache

pytestmark = pytest.mark.skipif(not neo4j_db.configured(), reason="Neo4j is not configured")


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_GRAPH", "1")
    neo4j_db.forget()
    if not neo4j_db.available():
        pytest.skip("the Neo4j graph is not loaded or not reachable")


def nodes() -> int:
    return neo4j_db.read("MATCH (n) RETURN count(n) AS n")[0]["n"]


def test_a_write_inside_a_read_is_refused_by_the_server():
    before = nodes()
    with pytest.raises(neo4j_db.SafeError):
        neo4j_db.read("CREATE (n:Entity {id: 'test:should-not-exist'}) RETURN n.id AS id")
    assert nodes() == before


def test_a_slow_read_is_stopped():
    t = time.time()
    with pytest.raises(neo4j_db.SafeError):
        neo4j_db.read("UNWIND range(1, 300000000) AS x WITH x WHERE x % 7 = 0 RETURN count(x) AS n", timeout=0.5)
    assert time.time() - t < 15


def test_everything_that_must_hold_holds():
    with db.connect() as c:
        assert [(w, d) for w, ok, d in load.check_neo4j(c) if not ok] == []


def test_an_unreachable_server_leaves_the_graph_unavailable(monkeypatch):
    neo4j_db.close()
    monkeypatch.setenv("NEO4J_URI", "neo4j+s://unreachable.invalid")
    neo4j_db.forget()
    try:
        assert not service.available()
    finally:
        neo4j_db.close()
        monkeypatch.undo()
        neo4j_db.forget()


class ToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def call(**args) -> AIMessage:
    return use("graph_query", **args)


def use(tool: str, **args) -> AIMessage:
    return AIMessage("", tool_calls=[{"name": tool, "args": args, "id": f"{tool}{len(args)}{str(args)[:40]}"}])


BUILT = ("MATCH (m:Model) WHERE any(a IN m.aliases WHERE a CONTAINS 'bronco sport') MATCH (p:Plant)-[b:BUILDS]->(m) "
         "RETURN DISTINCT p.name AS plant, b.years AS model_years, b.source_id AS source_id ORDER BY plant")


def ask(monkeypatch, *replies, question="Where is the Bronco Sport built, and for which model years?", cutoff=None, kept=None):
    kept = {} if kept is None else kept
    monkeypatch.setattr(cache, "get", lambda *a, **k: kept.get("hit"))
    monkeypatch.setattr(cache, "put", lambda conn, key, *a, **k: kept.__setitem__("put", a[-1]))
    monkeypatch.setattr(graph_agent.config, "model_configured", lambda: "test")
    ctx = ag.RunContext(db.connect)
    ctx.use_model, ctx.deadline = True, time.monotonic() + 60
    model = ToolModel(messages=iter([*replies, AIMessage("done")]))
    model.callbacks = [ag.CallCounter(ctx)]
    monkeypatch.setattr(graph_agent, "_models", lambda c, kind=None: ([model], []))
    with db.connect() as conn:
        return graph_agent.find(ctx, conn, question, cutoff), ctx


def test_the_model_ends_the_run_after_the_query_returns_rows(monkeypatch):
    found, ctx = ask(monkeypatch, call(query=BUILT, title="Where the Bronco Sport is built", caption="Plants"))
    assert ctx.llm_calls == 2 and found["tables"][0]["rows"] and found["findings"]
    assert found["findings"][0]["sources"][0]["source"]["publisher"]                  # a real Source, found from the row's source_id


def test_a_refused_query_is_sent_back_and_the_fixed_one_is_used(monkeypatch):
    found, ctx = ask(monkeypatch, call(query="MATCH (n:Model) DETACH DELETE n RETURN 1"), call(query=BUILT, title="Plants", caption="Plants"))
    steps = ctx.understanding["graph_agent"]["steps"]
    assert ctx.llm_calls == 3 and "only a query that reads" in steps[0]["result"] and found["tables"][0]["rows"]
    assert neo4j_db.read("MATCH (m:Model) RETURN count(m) AS n")[0]["n"] > 0


TOOLS = [("recall_suppliers", {"plants_or_places": ["Kentucky"]}), ("supplier_ties", {"kind": "takeover", "companies": ["Takata"]}),
         ("investigations", {"models": ["Escape"]}), ("complaints", {"count_by": "system", "models": ["Explorer"]}), ("list_recalls", {"suppliers": ["Magna"]}),
         ("follow_up_recalls", {"recall_numbers": ["22V859"]}), ("plants_and_models", {"plants_or_places": ["Mexico"]}), ("recall_blame", {"models": ["F-150"]})]


@pytest.mark.parametrize("tool,args", TOOLS)
def test_an_answer_is_plain_json_as_saving_needs(tool, args):
    import json
    with db.connect() as c:
        got = graph_agent._template(c, tool, args, None)
    assert got["findings"] and json.dumps(got)                     # no dates or other Neo4j values left in it


@pytest.mark.parametrize("q", ["LOAD CSV FROM 'https://example.com/x.csv' AS r RETURN r", "CALL apoc.load.json('https://example.com/x') YIELD value RETURN value",
                               "MATCH (m:Model) RETURN apoc.util.sha1([m.name]) AS x", "CREATE (n:Entity {id: 'test:x'}) RETURN n.id AS id", "MATCH (n:Model) DETACH DELETE n"])
def test_the_read_guard_refuses_writes_loads_and_procedures(q):
    before = nodes()
    try:
        neo4j_db.read_model(q)
        refused = False
    except (neo4j_db.CypherRejected, neo4j_db.SafeError):
        refused = True
    assert nodes() == before
    if "apoc.util" not in q:                                        # an APOC function only computes; it may pass
        assert refused


def test_a_plain_read_passes_the_guard():
    assert neo4j_db.read_model("MATCH (m:Model {id: 'model:bronco'}) RETURN m.name AS name") == [{"name": "Bronco"}]


def test_a_template_looks_up_the_names_itself(monkeypatch):
    kept: dict = {}
    found, ctx = ask(monkeypatch, use("plants_and_models", models=["Bronco Sport"]), kept=kept)
    assert [s["tool"] for s in ctx.understanding["graph_agent"]["steps"]] == ["plants_and_models"] and ctx.llm_calls == 2
    with db.connect() as c:
        assert found == graph_agent._template(c, "plants_and_models", {"models": ["model:bronco-sport"]}, None)      # an id from find works too
    assert kept["put"] == {"calls": [{"tool": "plants_and_models", "args": {"models": ["Bronco Sport"]}}]}
    again, ctx2 = ask(monkeypatch, kept={"hit": kept["put"]})                                  # the cache replays the calls: no model request
    assert again == found and ctx2.llm_calls == 0 and ctx2.understanding["graph_agent"]["source"] == "cache"


def test_with_a_cutoff_the_templates_keep_it_and_plants_are_refused(monkeypatch):
    from datetime import date
    found, ctx = ask(monkeypatch, use("plants_and_models", models=["Bronco"]), use("list_recalls", suppliers=["Magna"]), cutoff=date(2023, 1, 1))
    steps = ctx.understanding["graph_agent"]["steps"]
    assert steps[0]["result"].startswith("refused") and all(r["received"] <= "2023-01-01" for r in found["tables"][0]["rows"])


PER_LINK = ("MATCH (c:Company)-[l:SUPPLIED_PART_IN]->(:Recall) MATCH (c)-[:LOCATED_IN]->(:Place {name: 'Mexico'}) "
            "RETURN c.name AS supplier, l.source_id AS source_id ORDER BY supplier")
PER_SUPPLIER = ("MATCH (c:Company)-[l:SUPPLIED_PART_IN]->(:Recall) MATCH (c)-[:LOCATED_IN]->(:Place {name: 'Mexico'}) "
                "RETURN c.name AS supplier, count(l) AS recalls, collect(l.source_id)[0] AS source_id ORDER BY supplier")


def test_repeated_rows_are_sent_back_once_and_the_fixed_query_is_used(monkeypatch):
    found, ctx = ask(monkeypatch, call(query=PER_LINK, title="Suppliers in Mexico"), call(query=PER_SUPPLIER, title="Suppliers in Mexico"))
    steps = ctx.understanding["graph_agent"]["steps"]
    assert ctx.llm_calls == 3 and "repeated" in steps[0]["result"]
    names = [r["supplier"] for r in found["tables"][0]["rows"]]
    assert len(names) == len(set(names)) > 30 and "recalls" in found["tables"][0]["rows"][0]


NODE_IDS = ("MATCH (c:Company)-[:SUPPLIED_PART_IN]->(:Recall) MATCH (c)-[:LOCATED_IN]->(:Place {name: 'Mexico'}) "
            "RETURN DISTINCT c.name AS supplier, c.id AS source_id ORDER BY supplier")


def test_rows_without_a_real_source_are_sent_back_once(monkeypatch):
    found, ctx = ask(monkeypatch, call(query=NODE_IDS, title="Suppliers in Mexico"), call(query=PER_SUPPLIER, title="Suppliers in Mexico"))
    steps = ctx.understanding["graph_agent"]["steps"]
    assert ctx.llm_calls == 3 and "no source" in steps[0]["result"] and len(found["findings"]) == graph_agent.SHOWN


def test_an_unclear_name_is_sent_back_with_the_candidates(monkeypatch):
    found, ctx = ask(monkeypatch, use("list_recalls", suppliers=["Continental"]), use("list_recalls", suppliers=["Continental Automotive"]))
    steps = ctx.understanding["graph_agent"]["steps"]
    assert steps[0]["result"].startswith("unclear") and "Continental Tire" in steps[0]["result"] and ctx.llm_calls == 3 and found["findings"]


def test_who_was_blamed_and_who_supplied_parts_are_different_tools():
    with db.connect() as c:
        blamed = graph_agent._template(c, "recall_blame", {"models": ["F-150"]}, None)
        supplied = graph_agent._template(c, "recall_suppliers", {"models": ["F-150"]}, None)
        on_plant = graph_agent._template(c, "recall_blame", {"blamed_kind": "plant", "blamed": ["Kansas City Assembly Plant"]}, None)
    assert "put 8 recalls of F-150 down to" in blamed["headline"] and "outside suppliers had parts" in supplied["headline"]
    assert [r["recall"] for r in on_plant["tables"][0]["rows"]] == ["22V621"]


def test_two_parts_are_both_answered_before_the_model_ends_the_run(monkeypatch):
    found, ctx = ask(monkeypatch, use("plants_and_models", models=["F-250"]), use("complaints", models=["F-250"]))
    assert [s["tool"] for s in ctx.understanding["graph_agent"]["steps"]] == ["plants_and_models", "complaints"] and ctx.llm_calls == 3
    assert len(found["tables"]) == 2
