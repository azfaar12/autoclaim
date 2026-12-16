"""Transparent two-year projection of quarterly U.S. sales. Pure functions: same input, same output.

Method (deliberately simple and checkable):
  * trailing growth g = (sum of last 4 quarters) / (sum of the 4 quarters before) - 1
  * base case: each future quarter = the same quarter one year earlier (actual or projected) x (1 + g * phi^year), phi = 0.5 (growth fades)
  * uncertainty: rolling-origin backtest of the same method on the history; low/high = base x (1 -/+ 1.5 x MAPE of that horizon), floored at 4%
It is an estimate from past sales only, not company guidance.
"""
from __future__ import annotations
from dataclasses import dataclass, field

PHI = 0.5
BAND_K = 1.5
BAND_FLOOR = 0.04
MIN_QUARTERS = 12          # below this the method refuses; the seasonal pattern and the backtest would be unreliable
MIN_BACKTEST_POINTS = 6


def next_period(p: str) -> str:
    y, q = int(p[:4]), int(p[5])
    return f"{y + (q == 4)}Q{1 if q == 4 else q + 1}"


def prev_period(p: str, n: int = 1) -> str:
    y, q = int(p[:4]), int(p[5])
    t = y * 4 + (q - 1) - n
    return f"{t // 4}Q{t % 4 + 1}"


def contiguous(periods: list[str]) -> bool:
    return all(periods[i + 1] == next_period(periods[i]) for i in range(len(periods) - 1))


@dataclass
class Projection:
    period: str
    base: float
    low: float
    high: float
    horizon: int


@dataclass
class Result:
    ok: bool
    reason: str | None = None
    growth: float | None = None
    last4: float | None = None
    prior4: float | None = None
    projections: list[Projection] = field(default_factory=list)
    backtest: dict = field(default_factory=dict)       # {horizon: mape}
    n_points: int = 0


def _project(vals: list[float], periods: list[str], horizon: int) -> list[tuple[str, float]]:
    s = sum(vals[-4:]); p = sum(vals[-8:-4])
    g = s / p - 1
    series = list(vals); per = list(periods); out = []
    for h in range(1, horizon + 1):
        period = next_period(per[-1])
        year = (h - 1) // 4 + 1
        base = series[-4] * (1 + g * PHI ** year)
        series.append(base); per.append(period); out.append((period, base))
    return out


def backtest(vals: list[float], periods: list[str], horizon: int = 8) -> dict[int, float]:
    """Mean absolute percentage error by forecast horizon, using every origin with at least 8 quarters of history."""
    errs: dict[int, list[float]] = {}
    for origin in range(8, len(vals)):                     # history = vals[:origin]
        fc = _project(vals[:origin], periods[:origin], min(horizon, len(vals) - origin))
        for h, (_, f) in enumerate(fc, 1):
            actual = vals[origin + h - 1]
            errs.setdefault(h, []).append(abs(f - actual) / actual)
    return {h: sum(e) / len(e) for h, e in errs.items()}


def project(periods: list[str], values: list[float], horizon: int = 8) -> Result:
    n = len(values)
    if n < MIN_QUARTERS:
        return Result(False, f"only {n} usable quarters; at least {MIN_QUARTERS} are needed for a seasonal projection with a backtest", n_points=n)
    if not contiguous(periods):
        return Result(False, "the quarterly series has gaps, which would distort the seasonal pattern", n_points=n)
    bt = backtest(values, periods)
    npts = sum(1 for _ in bt)
    if sum(1 for h in bt) == 0:
        return Result(False, "not enough history to backtest", n_points=n)
    overall = sum(bt.values()) / len(bt)
    last4, prior4 = sum(values[-4:]), sum(values[-8:-4])
    g = last4 / prior4 - 1
    proj = []
    band = BAND_FLOOR
    for h, (period, base) in enumerate(_project(values, periods, horizon), 1):
        m = bt.get(h, overall)
        band = max(band, BAND_K * m)               # uncertainty never shrinks with the horizon (late horizons have few backtest points)
        proj.append(Projection(period, base, base * (1 - band), base * (1 + band), h))
    return Result(True, None, g, last4, prior4, proj, bt, n)
