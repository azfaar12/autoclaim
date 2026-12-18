"""Off-script questions must reach the general path, never a canned answer; the summary must see what was retrieved."""
import time
from types import SimpleNamespace

import pytest

from investigator.agents import factory as ag
from investigator.agents.sql_agent import SqlOut, _build
from investigator.graph import planner
from investigator.services import summary as summ

OFF_SCRIPT = [
    "Which Ford model sold the most units in Q1 2026?",
    "How did Ford's hybrid sales change between 2022 and 2024?",
    "Did Chevrolet Equinox EV deliveries grow from Q2 to Q3 2025?",
    "How did the Ford Maverick do in 2025?",
    "What did Ford say about tariffs in its filings?",
    "Who sold more in Q3 2025, Ford or GM?",
    "What happened to Ford EV sales in 2025?",
    "Why did the Maverick fall in Q3 2025?",
    "Did Lincoln sales drop in Q2 2025?",
]


@pytest.mark.parametrize("q", OFF_SCRIPT)
def test_off_script_questions_are_not_given_a_canned_answer(q):
    assert planner.plan(q).route == "sql"


@pytest.mark.parametrize("q,route", [
    ("Why did Ford sell fewer vehicles in the U.S. in Q3 2025?", "delivery_hold"),
    ("Which three model lines contributed most to that sequential decline? Did any models offset it?", "ford_models"),
    ("Did GM's U.S. deliveries also fall from Q2 to Q3 2025?", "gm_peer"),
    ("Looking at the last 5 years, what can we say about the next 2 years of car sales for Ford?", "forecast"),
])
def test_canned_questions_keep_their_answers(q, route):
    assert planner.plan(q).route == route


QUOTE = {"company_name": "Ford", "doc_type": "10-Q", "publication_date": "2025-10-24", "file": "f.html", "ref": "f.html@abc", "locator": "b1",
         "quote": "Tariffs had a net EBIT impact of about $700 million."}


def payload(answer):
    return {"question": "q", "direct_answer": answer.direct_answer, "scope": answer.scope, "tables": answer.tables, "derived": {}, "sections": [],
            "claims": [{"text": c.text, "status": c.status} for c in answer.claims], "gaps": answer.gaps}


def plan_out(sql="select 1"):
    return SqlOut(sql=sql, search="tariff", company="ford", title="Ford Maverick sales")


class Recorder:
    def __init__(self, text):
        self.text, self.prompt = text, ""

    def stream(self, msgs, config=None):
        self.prompt = msgs[1][1]
        yield SimpleNamespace(content=self.text)


def summarise(monkeypatch, answer, text):
    llm = Recorder(text)
    monkeypatch.setattr(ag, "_make_llm", lambda model=None: llm)
    monkeypatch.setenv("GROQ_API", "k")
    return llm, summ.stream_summary(payload(answer), "sql", lambda *a: None, time.monotonic() + 60, True)


def test_summary_receives_rows_and_quotes(monkeypatch):
    a = _build("q", plan_out(), ["quarter", "units"], [("2025Q1", 38015)], [QUOTE], None)
    llm, out = summarise(monkeypatch, a, "Maverick sold 38,015 units in Q1 2025.")
    assert out["source"] == "model" and "units=38015" in llm.prompt and "$700 million" in llm.prompt
    assert a.claims[0].evidence and a.claims[0].evidence[0] in a.evidence


def test_figure_not_in_the_retrieved_rows_is_discarded(monkeypatch):
    a = _build("q", plan_out(), ["quarter", "units"], [("2025Q1", 38015)], [], None)
    _, out = summarise(monkeypatch, a, "Maverick sold 99,999 units.")
    assert out["source"] == "deterministic"


def test_nothing_found_says_so_without_calling_the_model(monkeypatch):
    a = _build("q", plan_out(), ["units"], [(None,)], [], None)
    llm, out = summarise(monkeypatch, a, "x")
    assert "is not available" in a.direct_answer and llm.prompt == "" and out["source"] == "deterministic"
