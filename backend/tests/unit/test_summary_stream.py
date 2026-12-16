import time
from types import SimpleNamespace
from investigator.agents import factory as ag
from investigator.services import summary as summ

PAYLOAD = {"direct_answer": "Ford's U.S. sales fell 66,573 units (-10.9%) from Q2 to Q3 2025.", "scope": {"company": "Ford"}, "tables": [], "derived": {},
           "claims": [{"text": "F-Series fell 14,727 units, 22.1% of the net decline.", "status": "measured"}], "gaps": ["No dealer inventory data."]}


class FakeLLM:
    def __init__(self, chunks): self.chunks = chunks
    def stream(self, msgs, config=None):
        for c in self.chunks:
            yield SimpleNamespace(content=c)


def run(monkeypatch, chunks, route="ford_sequential", use_llm=True):
    monkeypatch.setattr(ag, "_make_llm", lambda model=None: FakeLLM(chunks))
    monkeypatch.setenv("GROQ_API", "test-key")
    ev = []
    out = summ.stream_summary(PAYLOAD, route, lambda n, d: ev.append((n, d)), time.monotonic() + 60, use_llm)
    return out, ev


def test_tokens_stream_then_final(monkeypatch):
    out, ev = run(monkeypatch, ["Ford sold ", "66,573 fewer vehicles ", "in Q3 2025, mostly F-Series (14,727)."])
    names = [n for n, _ in ev]
    assert names[0] == "summary_start" and names.count("token") == 3 and names[-1] == "summary_final"
    assert out["source"] == "model" and out["text"].startswith("Ford sold 66,573")


def test_fabricated_number_replaces_summary_with_verified_text(monkeypatch):
    out, ev = run(monkeypatch, ["Ford sold ", "90,000 fewer vehicles."])
    assert [n for n, _ in ev][-1] == "summary_replaced"
    assert out["source"] == "deterministic" and out["text"] == PAYLOAD["direct_answer"] and "90000" in out["note"]


def test_no_model_for_refused_or_deterministic_mode(monkeypatch):
    for route, use in (("refused", True), ("ford_sequential", False)):
        out, ev = run(monkeypatch, ["x"], route, use)
        assert ev == [] and out["source"] == "deterministic"


def test_stream_failure_falls_back(monkeypatch):
    class Boom:
        def stream(self, *a, **k):
            yield SimpleNamespace(content="Ford ")
            raise RuntimeError("429")
    monkeypatch.setattr(ag, "_make_llm", lambda model=None: Boom()); monkeypatch.setenv("GROQ_API", "k")
    ev = []
    out = summ.stream_summary(PAYLOAD, "ford_sequential", lambda n, d: ev.append(n), time.monotonic() + 60, True)
    assert out["source"] == "deterministic" and ev[-1] == "summary_replaced"
