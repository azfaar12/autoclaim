import time
from investigator.core.limits import TokenBudget, est_tokens, note_429, budget_for
from investigator.services.cache import make_key


def test_budget_allows_then_waits():
    b = TokenBudget(1000)
    assert b.wait_needed(600) == 0
    b.reserve(600)
    assert b.wait_needed(300) == 0
    w = b.wait_needed(500)
    assert 55 < w <= 61            # must wait for the first reservation to age out


def test_budget_correction_and_expiry():
    b = TokenBudget(1000)
    b.reserve(800); b.correct(800, 200)
    assert b.used() == 200 and b.wait_needed(700) == 0
    b.events[0] = (time.monotonic() - 61, 200)
    assert b.used() == 0


def test_429_message_updates_window():
    note_429("m-test", "Rate limit reached ... Limit 8000, Used 5440, Requested 3537. Please try again in 7.3s")
    assert budget_for("m-test").used() == 5440


def test_estimate_scales_with_text():
    assert est_tokens(["x" * 3200]) > est_tokens(["x" * 320])


def test_cache_key_is_stable_and_scoped():
    a = make_key("delivery_hold", "quality", "Why  did Ford?", None, "v1", "m")
    assert a == make_key("delivery_hold", "quality", "why did ford?", None, "v1", "m")
    assert a != make_key("delivery_hold", "quality", "why did ford?", None, "v2", "m")      # corpus change invalidates
    assert a != make_key("delivery_hold", "filings", "why did ford?", None, "v1", "m")
