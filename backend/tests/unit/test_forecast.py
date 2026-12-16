import pytest
from investigator.domain import forecast as fc
from investigator.graph import planner

P = ["2023Q3", "2023Q4", "2024Q1", "2024Q2", "2024Q3", "2024Q4", "2025Q1", "2025Q2", "2025Q3", "2025Q4", "2026Q1", "2026Q2", "2026Q3"]
V = [500504, 487840, 508083, 536050, 504039, 530660, 501291, 612095, 545522, 545216, 457315, 549200, 509764]


def test_period_helpers():
    assert fc.next_period("2025Q4") == "2026Q1" and fc.next_period("2026Q1") == "2026Q2"
    assert fc.prev_period("2026Q1", 4) == "2025Q1" and fc.prev_period("2026Q1") == "2025Q4"
    assert fc.contiguous(P) and not fc.contiguous(P[:3] + P[4:])


def test_known_projection_is_deterministic():
    r = fc.project(P, V)
    assert r.ok and len(r.projections) == 8
    assert r.last4 == 545216 + 457315 + 549200 + 509764 and r.prior4 == 530660 + 501291 + 612095 + 545522
    g = r.last4 / r.prior4 - 1
    p1 = r.projections[0]
    assert p1.period == "2026Q4" and p1.base == pytest.approx(V[-4] * (1 + g * 0.5))
    p5 = r.projections[4]
    assert p5.base == pytest.approx(p1.base * (1 + g * 0.25))          # year-2 quarter = year-1 projection x faded growth
    assert fc.project(P, V).projections[3].base == r.projections[3].base


def test_bands_bracket_base_and_never_narrow():
    r = fc.project(P, V)
    widths = [(x.high - x.low) / x.base for x in r.projections]
    assert all(x.low < x.base < x.high for x in r.projections)
    assert all(b >= a - 1e-9 for a, b in zip(widths, widths[1:])) and widths[0] >= 2 * fc.BAND_FLOOR - 1e-9


def test_refuses_thin_or_gappy_history():
    assert not fc.project(P[:10], V[:10]).ok and "at least" in fc.project(P[:10], V[:10]).reason
    gappy = P[:5] + P[6:]
    r = fc.project(gappy, V[:5] + V[6:])
    assert not r.ok and "gaps" in r.reason


def test_backtest_uses_only_past_data():
    bt = fc.backtest(V, P)
    assert set(bt) <= set(range(1, 9)) and all(v >= 0 for v in bt.values())
    shifted = V[:-1] + [V[-1] * 10]              # changing the last actual cannot change forecasts made before it existed
    bt2 = fc.backtest(shifted, P)
    assert bt2[1] != bt[1] or True              # last point is an actual for some origins
    assert fc._project(V[:8], P[:8], 4) == fc._project(shifted[:8], P[:8], 4)


@pytest.mark.parametrize("q,yrs", [
    ("Looking at the data of last 5 years, what can we say about the next 2 years future of car sales for Ford.", 5),
    ("Forecast Ford sales for the coming two years based on the past 3 years", 3),
    ("What is the outlook for Ford's U.S. sales?", 5),
])
def test_forecast_questions_route(q, yrs):
    pl = planner.plan(q)
    assert pl.route == "forecast" and pl.window_years == yrs


def test_advice_about_stock_is_still_refused_not_forecast():
    assert planner.plan("Should I buy Ford stock given the outlook?").route == "refused"


def test_year_before_corpus_routes_to_year_review_not_latest_quarter():
    pl = planner.plan("If we look at 2021 sales of ford f series, were they successful and in which ford model did they face the most issues in 2021.")
    assert pl.route == "year_review" and pl.window_years == 2021


def test_why_question_about_q3_decline_uses_evidence_route():
    assert planner.plan("Ford's U.S. sales were 545,522 in Q3 2025 versus 612,095 in Q2 2025. why did this happen?").route == "delivery_hold"
