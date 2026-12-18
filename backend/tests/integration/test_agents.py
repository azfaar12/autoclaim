"""Agent layer with fixed model/tool responses: validator rules, partial failure, no live model needed."""
import pytest
from investigator.agents import factory as ag
from investigator.db import connection as db
from investigator.graph.runner import Runner

@pytest.fixture(autouse=True)
def _no_agent_cache(monkeypatch):
    """These tests inject fixed agent output; a cached real or injected result must never short-circuit them (nor be written for later runs)."""
    from investigator.services import cache
    monkeypatch.setattr(cache, "get", lambda *a, **k: None)
    monkeypatch.setattr(cache, "put", lambda *a, **k: None)


EV = "ev:ford-25B45-delivery-hold.pdf@5dbc5c567080.notice-1:p1"


def ctx_with(text="program 25B45 population of affected vehicles: 9 customer satisfaction program"):
    c = ag.RunContext(lambda: None)
    c.register(EV, text)
    return c


def claim(text, ids=(EV,), status="measured", figs=()):
    return ag.ClaimOut(text=text, evidence_ids=list(ids), status=status, quoted_figures=list(figs))


def test_rejects_evidence_not_seen_in_this_run():
    v = ag.validate_claims([claim("x", ["ev:made-up@abc.v1:p1"])], ctx_with())[0]
    assert not v.ok and "not present" in v.notes[0]


def test_rejects_quoted_figure_not_in_evidence():
    v = ag.validate_claims([claim("Population is 900.", figs=["900"])], ctx_with())[0]
    assert not v.ok and "quoted figure" in v.notes[0]
    assert ag.validate_claims([claim("Population is 9.", figs=["9"])], ctx_with())[0].ok


def test_rejects_uncited_factual_claim_but_allows_unsupported_label():
    assert not ag.validate_claims([claim("Fact.", [])], ctx_with())[0].ok
    assert ag.validate_claims([claim("Not established.", [], status="unsupported")], ctx_with())[0].ok


def test_causal_language_downgraded_when_source_states_no_cause():
    v = ag.validate_claims([claim("The hold caused the F-Series decline.", status="attributed_by_company")], ctx_with())[0]
    assert v.ok and v.status == "contextual" and "downgraded" in v.notes[0]
    c = ctx_with("sales fell primarily due to supplier shortage")
    assert ag.validate_claims([claim("Ford said sales fell due to a supplier shortage.", status="attributed_by_company")], c)[0].status == "attributed_by_company"


def test_tool_output_never_cuts_evidence_ids():
    rows = [{"evidence_id": f"ev:file-{i}.pdf@aaaaaaaaaaaa.notice-1:p1", "text": "x" * 300} for i in range(30)]
    out = ag._short(rows)
    assert len(out) < ag.MAX_TOOL_CHARS + 100 and "more rows omitted" in out
    assert out.count("ev:file-") == out.count(".notice-1:p1")


def test_tool_args_validated_and_campno_pattern():
    with pytest.raises(Exception):
        ag.CampArgs(campno="21V650000; drop table")
    assert ag.CampArgs(campno="21V650000").campno == "21V650000"
    with pytest.raises(Exception):
        ag.RankArgs(company="Tesla", baseline="2025Q2", current="2025Q3")


needs_db = pytest.mark.skipif(not db.database_url(), reason="DATABASE_URL not set")


@needs_db
def test_provider_limit_yields_partial_with_verified_deterministic_answer(monkeypatch):
    def boom(*a, **k): raise ag.ProviderLimit("provider rate limit; retry in 30s", 30)
    monkeypatch.setattr(ag, "run_agent", boom)
    events = []
    r = Runner(lambda: db.connect(), lambda e, d: events.append(e), mode="llm")
    a, meta = r.run("Investigate the F-Series decline. Was there a delivery hold that could explain it?")
    assert any(b["status"] == "partial" for b in meta["branches"]) and "partial_failure" in events
    assert "25B45" in " ".join(c.text for c in a.claims)           # deterministic findings survive
    assert any("Partial coverage" in g for g in a.gaps)


@needs_db
def test_fabricated_agent_claim_is_rejected_and_valid_one_kept(monkeypatch):
    def fake(ctx, kind, task, tb):
        ctx.register(EV, "population of affected vehicles: 9")
        return ag.Findings(summary="s", gaps=[], claims=[
            claim("25B45 covers 9 U.S. vehicles.", figs=["9"]),
            claim("25B45 covers 5,000 vehicles.", figs=["5,000"]),
            claim("Cites a ghost.", ["ev:ghost@x.v1:p9"])])
    monkeypatch.setattr(ag, "run_agent", fake)
    r = Runner(lambda: db.connect(), lambda e, d: None, mode="llm")
    a, meta = r.run("Investigate the F-Series decline. Was there a delivery hold that could explain it?")
    texts = " ".join(c.text for c in a.claims)
    assert "covers 9 U.S. vehicles" in texts and "5,000" not in texts and "ghost" not in texts
    q = next(b for b in meta["branches"] if b["agent"] == "quality (model agent)")
    assert "1 claims validated, 2 rejected" in q["detail"]


@needs_db
def test_numbers_come_from_tools_not_model(monkeypatch):
    monkeypatch.setattr(ag, "run_agent", lambda *a, **k: ag.Findings(summary="F-Series fell 99,999 units", claims=[], gaps=[]))
    a, _ = Runner(lambda: db.connect(), lambda e, d: None, mode="llm").run("Did Ford sell fewer vehicles in the U.S. in Q3 2025 than in Q2?")
    assert "66,573" in a.direct_answer and "99,999" not in a.direct_answer
