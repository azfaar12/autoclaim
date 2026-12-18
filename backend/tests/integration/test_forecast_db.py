import pytest
from investigator.db import connection as db
from investigator.domain import builders
from investigator.graph import planner
from investigator.tools.toolbox import Toolbox

pytestmark = pytest.mark.skipif(not db.database_url(), reason="DATABASE_URL not set")
Q = "Looking at the data of last 5 years, what can we say about the next 2 years future of car sales for Ford."


@pytest.fixture(scope="module")
def conn():
    with db.connect() as c:
        yield c


def test_cross_release_totals_agree(conn):
    """Each release's prior-year column must equal the total printed in the release a year earlier."""
    rows = conn.execute("select period, source_column, value from sales_observations where company_id='ford' and level='company_total' and period_type='quarter' and basis='us_sales'").fetchall()
    by = {}
    for p, col, v in rows:
        by.setdefault(p, set()).add(float(v))
    assert all(len(v) == 1 for v in by.values()), {p: v for p, v in by.items() if len(v) > 1}
    assert by["2026Q1"] == {457315.0} and by["2025Q4"] == {545216.0} and by["2024Q4"] == {530660.0}


def test_narrative_totals_reconcile(conn):
    n = {x["period"]: x for x in Toolbox(conn).ford_narrative_totals()}
    assert n["2026Q3"]["value"] == 509764 and n["2026H1"]["value"] == 1006515
    assert n["2026Q3"]["ytd"] - n["2026Q3"]["value"] == n["2026H1"]["value"]


def test_forecast_answer_is_labelled_and_sourced(conn):
    a = builders.build_answer(Toolbox(conn), planner.plan(Q), Q)
    assert a.direct_answer.startswith("Estimate, not a measured figure")
    assert "not investment advice" in a.direct_answer
    proj = [c for c in a.claims if c.status == "projection"]
    assert len(proj) == 2 and all(c.evidence for c in proj)
    assert not any(c.status == "measured" and "estimate" in c.text.lower() for c in a.claims)
    assert any(c.status == "unsupported" for c in a.claims)
    assert any("not 20" in g for g in a.gaps)                              # honest about the 5-year window
    assert all(e in a.evidence for c in a.claims for e in c.evidence)       # every citation resolves
    assert a.scope["available_history"].startswith("13 quarters")


def test_forecast_respects_cutoff(conn):
    from datetime import date
    a = builders.build_answer(Toolbox(conn, date(2025, 10, 15)), planner.plan(Q + " as of October 15, 2025"), Q)
    assert "can't produce a projection" in a.direct_answer or "13 quarters" not in str(a.scope.get("available_history"))


def _txt(a):
    return a.direct_answer + " " + " ".join(x["text"] for x in a.sections)


def test_year_review_never_reports_other_years_sales(conn):
    q = "If we look at 2021 sales of ford f series, were they successful and in which ford model did they face the most issues in 2021."
    a = builders.build_answer(Toolbox(conn), planner.plan(q), q)
    assert "545,522" not in _txt(a) and "203,797" in _txt(a) and "316,359" in _txt(a)   # from the user-supplied 2021 releases
    measured = [c for c in a.claims if c.status == "measured"]
    assert measured and all(c.evidence and "Ford-" in c.evidence[0] for c in measured)
    assert any("part-year releases" in g and "the rest of 2021 is missing" in g for g in a.gaps)
    assert a.tables and all(e in a.evidence for c in a.claims for e in c.evidence)


def test_annual_report_has_sec_date_and_two_sources_agree(conn):
    r = conn.execute("select publication_date, publication_provenance, accession, doc_type from sources where file='2023-Ford-Annual-Report.pdf'").fetchone()
    assert str(r[0]) == "2024-02-07" and r[1] == "sec_submissions" and r[2] == "0000037996-24-000009" and r[3] == "10-K"   # FY2023 10-K filing date, not the PDF's print date
    vals = {}
    for y, basis, pt, v, f in conn.execute("select a.year, a.basis, a.powertrain, a.value, s.file from annual_sales a join source_versions sv on sv.id=a.source_version_id and sv.is_current join sources s on s.id=sv.source_id"):
        vals.setdefault((y, basis, pt), set()).add(float(v))
    assert all(len(v) == 1 for v in vals.values()), "two reports disagree on a printed figure"
    assert vals[(2023, "us_sales", "total")] == {1995912.0} and vals[(2022, "us_sales", "total")] == {1864464.0}


def test_annual_2024_equals_sum_of_four_verified_quarters(conn):
    q = dict(conn.execute("select period, max(value) from sales_observations where company_id='ford' and level='company_total' and period_type='quarter' and basis='us_sales' and period in ('2024Q1','2024Q2','2024Q3','2024Q4') group by 1").fetchall())
    a = conn.execute("select max(value) from annual_sales where year=2024 and basis='us_sales' and powertrain='total'").fetchone()[0]
    assert len(q) == 4 and sum(float(v) for v in q.values()) == float(a) == 2078832.0


def test_2023_question_uses_annual_total_and_cutoff_hides_it(conn):
    from datetime import date
    q = "How did Ford do in 2023 in terms of U.S. sales and recalls?"
    pl = planner.plan(q); assert pl.route == "year_review"
    a = builders.build_answer(Toolbox(conn), pl, q)
    assert "1,995,912" in _txt(a) and any(c.status == "measured" and c.evidence for c in a.claims)
    early = builders.build_answer(Toolbox(conn, date(2023, 12, 1)), pl, q)          # before the Q4 2023 release (2024-01-04) and the 10-K were published
    assert "1,995,912" not in _txt(early)


def test_recall_timeline_ranks_years_and_cites_campaigns(conn):
    q = "When were the most Ford vehicles recalled?"
    pl = planner.plan(q); assert pl.route == "recall_timeline" and pl.company == "ford"
    a = builders.build_answer(Toolbox(conn), pl, q)
    rows = a.tables[0]["rows"]
    top = max(rows, key=lambda r: r["vehicles_potentially_affected"])
    assert str(top["year"]) in a.direct_answer and f"{top['vehicles_potentially_affected']:,}" in a.direct_answer
    assert all(e in a.evidence for c in a.claims for e in c.evidence) and all(c.evidence for c in a.claims)
    assert any("not unique vehicles" in g for g in a.gaps) and any("incomplete" in g for g in a.gaps)
    early = builders.build_answer(Toolbox(conn, __import__("datetime").date(2020, 12, 31)), pl, q)     # cutoff: nothing after it may be counted
    assert max(r["year"] for r in early.tables[0]["rows"]) <= 2020


def test_recall_timeline_does_not_hijack_other_routes():
    assert planner.plan("How much did GM accrue when it expanded the Bolt recall in 2021?").route == "bolt"
    assert planner.plan("Was there a delivery hold that could explain the F-Series decline, and which recalls?").route != "recall_timeline"


def test_off_topic_answer_is_short_and_has_no_internal_text(conn):
    for q, needle in (("How do I bake a cake?", "outside what I can help with"), ("Tell me about Ford's lawn mowers please", "couldn't turn that into")):
        a = builders.build_answer(Toolbox(conn), planner.plan(q), q)
        assert needle in a.direct_answer and len(a.direct_answer) < 220 and not a.gaps and not a.claims
        assert "This tool investigates" not in a.direct_answer and "Try asking" not in a.direct_answer


def test_year_review_headline_is_short_and_split_into_sections(conn):
    q = "How did Ford do in 2023 in terms of U.S. sales and recalls?"
    a = builders.build_answer(Toolbox(conn), planner.plan(q), q)
    assert len(a.direct_answer) < 260 and "1,995,912" in a.direct_answer and "F-Series" not in a.direct_answer     # the question was about Ford, not the F-Series line
    assert [s["heading"] for s in a.sections] == ["Sales", "Recalls", "How to read this"] and "not in corpus" not in a.scope["metric"]


def test_f_series_written_without_a_hyphen_is_still_answered_about_f_series(conn):
    q = "If we look at 2023 sales of ford f series, were they successful and in which ford model did they face the most issues in 2023?"
    a = builders.build_answer(Toolbox(conn), planner.plan(q), q)
    assert "F-Series" in a.direct_answer
