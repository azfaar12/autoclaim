"""The Neo4j side of the knowledge graph without a server: what the read guard looks for in a plan, the graph agent's tools, what a
model-written query's rows become, how the runner uses the agent, how join merges the graph's findings, and the password kept out of errors."""
from datetime import date


from investigator.agents import graph_agent
from investigator.domain.answers import Answer
from investigator.graph import planner, runner
from investigator.kg import neo4j_db

# ---------------- the read guard ----------------
def test_the_guard_finds_loads_and_procedures_anywhere_in_a_plan():
    plan = {"operatorType": "ProduceResults@neo4j", "children": [{"operatorType": "Filter@neo4j", "children": [{"operatorType": "LoadCSV@neo4j", "children": []}]}]}
    assert set(neo4j_db._operators(plan)) == {"ProduceResults", "Filter", "LoadCSV"}
    assert list(neo4j_db._operators({"operatorType": "ProcedureCall@neo4j"})) == ["ProcedureCall"] and list(neo4j_db._operators(None)) == []


def test_the_password_never_reaches_an_error(monkeypatch):
    monkeypatch.setenv("NEO4J_PASSWORD", "hunter2-secret")
    e = neo4j_db._safe(RuntimeError("auth failed for neo4j:hunter2-secret@host"))
    assert "hunter2-secret" not in str(e) and "<redacted>" in str(e)


def test_values_come_back_as_plain_python():
    class D:
        def to_native(self):
            return date(2025, 1, 2)
    assert neo4j_db.native({"a": [D()], "b": 1}) == {"a": [date(2025, 1, 2)], "b": 1}


# ---------------- a model-written query's rows ----------------
SRC = {"id": "vpic/batch-000.json", "title": "vPIC", "publisher": "NHTSA", "url": "https://vpic.nhtsa.dot.gov", "published": None, "sha256": "ab" * 32}


def test_rows_with_a_known_source_become_findings_and_the_rest_stay_in_the_table():
    got = {"cypher": "MATCH ...", "title": "Plants", "caption": "", "sources": {SRC["id"]: SRC},
           "rows": [{"plant": "Michigan Assembly", "model_years": [2021, 2022], "source_id": SRC["id"]}, {"plant": "Hermosillo", "model_years": [2022], "source_id": "made-up"}]}
    f = graph_agent.found_from("Where is the Bronco built?", got)
    assert [x["text"] for x in f["findings"]] == ["plant: Michigan Assembly; model years: 2021, 2022."]
    assert f["tables"][0]["rows"][1] == {"plant": "Hermosillo", "model_years": "2022"} and "source_id" not in f["tables"][0]["rows"][0]
    assert f["headline"] == "Plants: the connections data has 2 matching rows." and any("without a named source" in n for n in f["notes"])
    assert f["path"][0]["cypher"] == "MATCH ..." and graph_agent.found_from("q", {**got, "rows": []}) is None


def test_no_query_is_written_with_a_cutoff():
    names = lambda cut: [t.name for t in graph_agent._tools(None, {}, cut)]
    assert names(None)[-3:] == ["find", "get_schema", "graph_query"] and not {"find", "get_schema", "graph_query"} & set(names(date(2024, 1, 1)))
    assert "graph_query" in graph_agent.prompt(None) and "graph_query" not in graph_agent.prompt(date(2024, 1, 1))
    assert "LOCATED_IN" not in graph_agent.prompt(None) and len(graph_agent.prompt(None)) < 1800           # the schema is behind get_schema, not in every request


def test_each_tool_says_what_it_did_and_which_filters_it_used():
    assert graph_agent._did("recall_blame", {"models": ["F-150"]}) == "Did: listed the suppliers Ford's reports name as the cause; filters: models F-150."
    assert "(not who was blamed)" in graph_agent._did("recall_suppliers", {})
    assert graph_agent._did("complaints", {"count_by": "model", "model_years": [2020, 2021]}).endswith("filters: model years 2020, 2021.")
    assert graph_agent._did("list_recalls", {}) == "Did: listed the recalls; no filters."


def test_without_a_model_the_agent_says_so(monkeypatch):
    class Ctx:
        understanding: dict = {}
        use_model = False
    monkeypatch.setattr(graph_agent.graph, "available", lambda: True)
    monkeypatch.setattr(graph_agent.graph, "loaded_at", lambda: "t")
    monkeypatch.setattr(graph_agent.graph, "schema_text", lambda: "schema")
    monkeypatch.setattr(graph_agent.cache, "get", lambda *a, **k: None)
    ctx = Ctx()
    assert graph_agent.find(ctx, None, "Where is the Bronco built?") is None and ctx.understanding["graph_agent"]["skipped"] == "model unavailable"


def test_answers_from_several_tools_are_merged_in_order():
    one = {"headline": "A.", "tables": [{"title": "t1", "rows": [{"a": 1}]}], "findings": [{"text": "x."}], "notes": ["n", "m"], "path": [{"step": "1"}]}
    two = {"headline": "B.", "tables": [{"title": "t2", "rows": [{"b": 2}]}], "findings": [{"text": "y."}], "notes": ["n"], "path": [{"step": "2"}]}
    got = graph_agent.merge("q", {"found": [one, two], "queries": []})
    assert got["headline"] == "A. B." and [t["title"] for t in got["tables"]] == ["t1", "t2"] and got["notes"] == ["n", "m"]
    assert graph_agent.merge("q", {"found": [], "queries": []}) is None


# ---------------- the orchestrator ----------------
class Conn:
    def close(self):
        pass

    def rollback(self):
        pass


def make(monkeypatch, found=None, available=True, skipped=None):
    monkeypatch.setattr(runner.graph, "available", lambda: available)

    def agent(ctx, conn, q, cut):
        if skipped:
            ctx.understanding.setdefault("graph_agent", {})["skipped"] = skipped
        return found
    monkeypatch.setattr(runner.graph_agent, "find", agent)
    return runner.Runner(lambda: Conn(), lambda *a: None, mode="deterministic")


FOUND = {"headline": "h", "tables": [{"title": "t", "rows": [{"a": 1}]}], "findings": [{"text": "x.", "status": "measured", "sources": [{"source": SRC, "locator": "r", "quote": None}]}],
         "notes": ["n"], "path": [{"step": "s", "count": 1, "examples": []}]}


def test_the_runner_asks_the_graph_agent(monkeypatch):
    assert make(monkeypatch, found=FOUND)._graph_found(Conn(), "q", None) == (FOUND, "agent")
    assert make(monkeypatch)._graph_found(Conn(), "q", None) == (None, "none")
    assert make(monkeypatch, skipped="model unavailable")._graph_found(Conn(), "q", None) == (None, "unavailable")
    assert make(monkeypatch, found=FOUND, available=False)._graph_found(Conn(), "q", None) == (None, "unavailable")


def test_the_links_branch_reports_what_it_found(monkeypatch):
    s = {"plan": planner.Plan("sql", sources=["figures", "links"]), "question": "q"}
    assert make(monkeypatch, found=FOUND).links(s)["links"] == {"status": "ok", "found": FOUND}
    r = make(monkeypatch)
    assert r.links(s)["links"]["status"] == "no_matches" and r.ctx.understanding["links_branch"]["how"] == "none"


def test_join_adds_the_graphs_findings_to_the_general_answer():
    from investigator.domain import graph_answer
    ans = Answer("q", "figures", {})
    runner.Runner._add_graph(ans, graph_answer.build("q", FOUND, None))
    assert [c.text for c in ans.claims] == ["x."] and ans.tables == FOUND["tables"] and ans.gaps == ["n"] and all(e in ans.evidence for e in ans.claims[0].evidence)


def test_neo4j_credentials_are_redacted_from_logs():
    from investigator.core.guardrails import SECRET
    assert "abc123" not in SECRET.sub("[redacted]", "NEO4J_PASSWORD=abc123")
    assert "pw" not in SECRET.sub("[redacted]", "connecting to neo4j+s://neo4j:pw@x.databases.neo4j.io failed")


def test_repeated_rows_count_once_and_a_capped_result_says_so():
    rows = [{"supplier": "Aptiv", "location": "Mexico", "source_id": SRC["id"], "quote": None}] * 3 + [{"supplier": "Bosch", "location": "Mexico", "source_id": SRC["id"], "quote": "q"}]
    assert [r["supplier"] for r in graph_agent.distinct(rows)] == ["Aptiv", "Bosch"]
    f = graph_agent.found_from("q", {"cypher": "c", "title": "t", "sources": {SRC["id"]: SRC}, "rows": rows})
    assert len(f["tables"][0]["rows"]) == 2 and f["headline"] == "t: the connections data has 2 matching rows."
    many = [{"n": i, "source_id": SRC["id"]} for i in range(50)]
    f = graph_agent.found_from("q", {"cypher": "c", "title": "t", "sources": {SRC["id"]: SRC}, "rows": many})
    assert "at least 50" in f["headline"] and any("more than are shown" in n for n in f["notes"])
