"""Milestone 3: service/API behaviour against the real database (deterministic mode; no model calls)."""
import json, os, uuid, pytest
from fastapi.testclient import TestClient
from investigator.db import connection as db
from investigator import main as api
from investigator.api import deps
from investigator.services.investigation_service import InvestigationService, Busy, NotFound

pytestmark = pytest.mark.skipif(not db.database_url(), reason="DATABASE_URL not set")
Q = "Why did Ford sell fewer vehicles in the U.S. in Q3 2025?"


@pytest.fixture(scope="module")
def users():
    with db.connect() as c:
        rows = c.execute("select distinct owner_id from conversations limit 2").fetchall()
    if len(rows) < 2:
        pytest.skip("need two existing users")
    return str(rows[0][0]), str(rows[1][0])


@pytest.fixture()
def conv(users):
    owner, _ = users
    with db.connect() as c:
        cid = c.execute("insert into conversations (owner_id, title, kind) values (%s,'New chat','investigator') returning id", (owner,)).fetchone()[0]
        c.commit()
    yield str(cid)
    with db.connect() as c:
        c.execute("delete from conversations where id=%s", (cid,)); c.commit()


def svc():
    return InvestigationService(lambda: db.connect(), mode="deterministic")


def collect(it):
    return list(it)


def test_stream_persists_before_done_and_dedupes(users, conv):
    owner, _ = users
    s = svc()
    ev = collect(s.stream(owner, conv, "req-00000001", Q))
    names = [n for n, _ in ev]
    assert names[0] == "branch_start" and "tool_finish" in names and "evidence_available" in names
    assert names.index("answer_ready") < names.index("done") and ev[-1][1]["status"] in ("complete", "partial")
    payload = next(d for n, d in ev if n == "answer_ready")["payload"]
    assert payload["schema_version"] == 1 and payload["claims"] and payload["evidence"]
    assert all("source_id" in e for e in payload["evidence"].values())
    with db.connect() as c:
        assert c.execute("select count(*) from messages where conversation_id=%s", (conv,)).fetchone()[0] == 2
        assert c.execute("select status, tool_calls from investigation_runs where conversation_id=%s", (conv,)).fetchone()[0] in ("complete", "partial")
        assert c.execute("select count(*) from answer_snapshots s join investigation_runs r on r.id=s.run_id where r.conversation_id=%s", (conv,)).fetchone()[0] == 1
        assert c.execute("select run_lock_until is null from conversations where id=%s", (conv,)).fetchone()[0]
    # duplicate submission: replayed, no new model/tool work, no duplicate rows
    ev2 = collect(s.stream(owner, conv, "req-00000001", Q))
    assert [n for n, _ in ev2] == ["answer_ready", "done"] and ev2[0][1]["replayed"]
    with db.connect() as c:
        assert c.execute("select count(*) from messages where conversation_id=%s", (conv,)).fetchone()[0] == 2
        assert c.execute("select count(*) from investigation_runs where conversation_id=%s", (conv,)).fetchone()[0] == 1


def test_other_user_cannot_use_conversation(users, conv):
    _, other = users
    with pytest.raises(NotFound):
        collect(svc().stream(other, conv, "req-00000002", Q))
    with pytest.raises(NotFound):
        svc().load_conversation_messages(other, conv)


def test_followup_state_carries_cutoff(users, conv):
    owner, _ = users
    s = svc()
    collect(s.stream(owner, conv, "req-00000003", "As of October 1, 2025, what public evidence did we have about Ford's Q3 sales? What did the earnings filing add later?"))
    with db.connect() as c:
        st = c.execute("select saved_filters from conversations where id=%s", (conv,)).fetchone()[0]
    assert st["investigator"]["cutoff"] == "2025-10-01"


def test_unsupported_question_is_refused_cleanly(users, conv):
    owner, _ = users
    ev = collect(svc().stream(owner, conv, "req-00000004", "What is the weather?"))
    p = next(d for n, d in ev if n == "answer_ready")["payload"]
    assert p["meta"]["route"] == "unsupported" and p["meta"]["tool_calls"] == 0


def test_api_requires_valid_token_and_exposes_no_paths():
    c = TestClient(api.app)
    assert c.post("/v1/investigations", json={}).status_code == 401
    assert c.post("/v1/investigations", headers={"Authorization": "Bearer nope"}, json={}).status_code == 401
    assert c.get("/v1/corpus/summary").status_code == 401
    api.app.dependency_overrides[deps.current_user] = lambda: {"sub": str(uuid.uuid4())}
    try:
        assert c.get("/v1/sources/..%2f..%2f.env/file").status_code == 404
        assert c.get("/v1/sources/not-a-uuid/file").status_code == 404
        r = c.get("/v1/corpus/summary"); assert r.status_code == 200
        j = r.json(); assert j["files"] >= 56 and j["tables_verified"] >= 5 and j["gaps"]
        src = next(s for s in j["sources"] if s["file"] == "ford-us-sales-2025-q3.pdf")
        t = c.get(f"/v1/sources/{src['id']}/table").json(); assert t["tables"][0]["cells"]
        assert c.get(f"/v1/sources/{src['id']}/page/1.png").headers["content-type"] == "image/png"
        assert c.get(f"/v1/sources/{src['id']}/page/999.png").status_code == 404
        f = c.get(f"/v1/sources/{src['id']}/file"); assert f.headers["content-type"] == "application/pdf"
    finally:
        api.app.dependency_overrides.clear()


def test_ready_and_health():
    c = TestClient(api.app)
    assert c.get("/health").json() == {"status": "ok"}
    r = c.get("/ready"); assert r.status_code == 200 and r.json()["corpus_imported"]


def test_sse_order_tokens_before_answer_ready(users, conv, monkeypatch):
    from types import SimpleNamespace
    from investigator.agents import factory as ag
    class Fake:
        def stream(self, m, config=None):
            for t in ["Ford sold ", "66,573 fewer ", "vehicles in Q3 2025."]:
                yield SimpleNamespace(content=t)
    monkeypatch.setattr(ag, "_make_llm", lambda model=None: Fake())
    owner, _ = users
    s = InvestigationService(lambda: db.connect(), mode="llm")
    ev = collect(s.stream(owner, conv, "req-00000077", Q))
    names = [n for n, _ in ev]
    assert names.count("token") == 3 and names.index("headline") < names.index("token")
    assert names.index("summary_final") < names.index("answer_ready") < names.index("done") and names[-1] == "done"
    payload = next(d for n, d in ev if n == "answer_ready")["payload"]
    assert payload["summary"]["source"] == "model" and payload["summary"]["text"].startswith("Ford sold 66,573")
    with db.connect() as c:
        assert c.execute("select content from messages where conversation_id=%s and role='assistant'", (conv,)).fetchone()[0].startswith("Ford sold")
