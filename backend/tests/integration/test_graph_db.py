"""The knowledge graph in Neo4j with the chatbot: the templates respect model years and cutoffs, the path stays with administrators, the explorer's
search and links, and that the Postgres copy is gone. Skipped without the Neo4j settings or a loaded graph."""
import json
import uuid
import pytest
from investigator.db import sql_executor
from investigator.core import config
from investigator.db import connection as db
from investigator.agents import graph_agent
from investigator.graph.runner import Runner
from investigator.kg import neo4j_db, service, store_neo4j

pytestmark = pytest.mark.skipif(not db.database_url() or not neo4j_db.configured(), reason="DATABASE_URL or the Neo4j settings not set")
Q = "Which suppliers' parts were recalled on models built in Kentucky?"


@pytest.fixture(autouse=True)
def _graph_on(monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_GRAPH", "1")               # off by default


@pytest.fixture(scope="module")
def conn():
    with db.connect() as c:
        neo4j_db.forget()
        if not neo4j_db.available():
            pytest.skip("the Neo4j graph is not loaded or not reachable")
        yield c


def test_the_postgres_copy_is_gone(conn):
    """Migration 0025 dropped the `kg` schema: the graph lives only in Neo4j."""
    assert conn.execute("select to_regnamespace('kg') is null").fetchone()[0]


def test_the_sql_agent_can_no_longer_read_the_graph(conn):
    """Migration 0024 dropped the four graph views: the graph answers through its own branch now."""
    for v in ("recall_details", "plant_models", "complaints_by_model", "supplier_customers"):
        with pytest.raises(Exception):
            sql_executor.run_sql(conn, f"select count(*) as n from {v}")
        conn.rollback()


def test_a_recall_reaches_a_plant_only_in_overlapping_model_years(conn):
    """Oakville stopped building the Edge after 2024 and never built the Bronco: neither may appear through it."""
    oakville = service.find(conn, "oakville", "plant")[0]["id"]
    r = graph_agent._template(conn, "list_recalls", {"count_by": "model", "plants_or_places": [oakville]}, None)
    models = {x["model"] for x in r["tables"][0]["rows"]}
    assert "Edge" in models and "Bronco" not in models
    f = {"recalls": None, "models": ["model:ranger"], "plants": ["plant:michigan-assembly"], "companies": None, "systems": None, "model_years": [2018], "from": None, "to": None, "cutoff": None, "caused": False, "at_fault": None, "cause_kind": None, "ids": None}
    assert store_neo4j.recalls(conn, "recall", f)[0]["recalls"] == 0                  # the plant built the Ranger from model year 2019


MAGNA = {"suppliers": ["Magna"]}
KENTUCKY = ("recall_suppliers", {"plants_or_places": ["Kentucky"]})


def test_supplier_counts_match_a_count_made_another_way(conn):
    n = neo4j_db.read("MATCH (:Company {id: 'company:magna'})-[:SUPPLIED_PART_IN]->(r:Recall) RETURN count(DISTINCT r) AS n")[0]["n"]
    assert len(graph_agent._template(conn, "list_recalls", MAGNA, None)["tables"][0]["rows"]) == n


def test_as_of_uses_only_what_was_known_then(conn):
    from datetime import date
    early, now = graph_agent._template(conn, "list_recalls", MAGNA, date(2023, 1, 1)), graph_agent._template(conn, "list_recalls", MAGNA, None)
    assert len(early["tables"][0]["rows"]) < len(now["tables"][0]["rows"]) and all(r["received"] <= "2023-01-01" for r in early["tables"][0]["rows"])
    with pytest.raises(service.Refused):                                       # which plant builds what has no date
        graph_agent._template(conn, *KENTUCKY, date(2023, 1, 1))


def test_every_finding_has_a_source_and_the_path_is_only_in_the_admin_record(monkeypatch, route_to):
    route_to("graph")
    monkeypatch.setattr(graph_agent, "find", lambda ctx, conn, q, cut: graph_agent._template(conn, *KENTUCKY, cut))     # what the agent's tool returns
    events = []
    ans, meta = Runner(db.connect, lambda n, d: events.append((n, d)), "deterministic").run(Q)
    assert meta["route"] == "graph" and ans.claims and all(c.evidence and set(c.evidence) <= set(ans.evidence) for c in ans.claims)
    assert all(e["publisher_url"].startswith("https://") for e in ans.evidence.values())
    path = meta["understanding"]["graph"]["path"]
    assert [p["step"] for p in path][:2] == ["place named in the question", "plants"]
    told = json.dumps([events, ans.to_dict(), {k: v for k, v in meta.items() if k != "understanding"}], default=str)
    assert "named in the question" not in told and "models built there" not in told


def test_a_failing_graph_falls_back(monkeypatch, route_to):
    route_to("graph")
    monkeypatch.setattr(graph_agent, "find", lambda *a: (_ for _ in ()).throw(RuntimeError("down")))
    monkeypatch.setattr(config, "model_configured", lambda: None)
    ans, meta = Runner(db.connect, lambda n, d: None, "deterministic").run(Q)
    assert meta["route"] == "sql" and meta["understanding"]["graph"] == {"error": "RuntimeError"} and ans.direct_answer


def test_search_entity_and_links(conn):
    hits = service.search(conn, "kentucky truck")
    assert hits[0]["id"] == "plant:kentucky-truck"
    assert service.search(conn, "%") == [] and service.entity(conn, "plant:" + uuid.uuid4().hex) is None
    e = service.entity(conn, "plant:kentucky-truck")
    g = next(g for g in e["groups"] if g["key"] == "out.builds.model")
    page = service.links(conn, e["id"], g["key"])
    assert len(page["items"]) == g["count"] and all(i["source"]["url"].startswith("https://") and i["years"] for i in page["items"])
    recalls = next(g for g in service.entity(conn, "model:f-150")["groups"] if g["key"] == "in.affects.recall")
    one, two = (service.links(conn, "model:f-150", recalls["key"], p)["items"] for p in (1, 2))
    assert len(one) == store_neo4j.PAGE and not {i["id"] for i in one} & {i["id"] for i in two}
