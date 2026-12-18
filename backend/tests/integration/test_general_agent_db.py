"""General-question path against the real database with a fixed model plan (no live model)."""
import time

import pytest

from investigator.agents import factory as ag, sql_agent
from investigator.db import connection as db
from investigator.services import cache
from investigator.tools.toolbox import Toolbox

pytestmark = pytest.mark.skipif(not db.database_url(), reason="DATABASE_URL not set")


@pytest.mark.parametrize("sql", ["", "select file from documents limit 2"])
def test_plan_is_cached_and_filings_are_searched(monkeypatch, sql):
    saved = []
    monkeypatch.setattr(cache, "get", lambda *a, **k: None)
    monkeypatch.setattr(cache, "put", lambda conn, *a, **k: saved.append(conn.execute("show transaction_read_only").fetchone()[0]) or conn.commit())
    monkeypatch.setattr(sql_agent, "_generate", lambda *a: sql_agent.SqlOut(sql=sql, search="tariffs", company="ford", title="Tariffs"))
    ctx = ag.RunContext(db.connect)
    ctx.deadline = time.monotonic() + 60
    with db.connect() as conn:
        a = sql_agent.answer(ctx, conn, "What did Ford say about tariffs?", Toolbox(conn))
    assert saved == ["off"]                                     # the plan is saved on a writable transaction
    assert a.claims and all(c.status == "attributed_by_company" and "tariff" in c.text.lower() for c in a.claims)


def test_follow_up_is_completed_from_the_previous_turn_without_a_model(monkeypatch):
    monkeypatch.setattr(sql_agent, "answer", lambda *a, **k: None)            # no model request: only the interpretation is under test
    from investigator.graph.runner import Runner
    state = {"turns": [{"q": "How did the Ford F-Series sell in 2023?", "a": "F-Series sold 1.0 million.", "route": "sql"}]}
    _, meta = Runner(lambda: db.connect(), lambda e, d: None, mode="deterministic").run("What about 2022?", state)
    assert meta["interpreted_as"] == "How did the Ford F-Series sell in 2022?" and meta["question_used"] == meta["interpreted_as"]
    _, meta = Runner(lambda: db.connect(), lambda e, d: None, mode="deterministic").run("How did GM sell in 2021?", state)
    assert "interpreted_as" not in meta
