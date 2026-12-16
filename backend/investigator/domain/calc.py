"""Arithmetic lives here (not in the LLM). Signed differences, explicit denominators."""
from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class Change:
    baseline: float
    current: float
    diff: float                 # current - baseline (signed)
    pct: float | None           # diff / baseline * 100; None when baseline == 0
    denominator: float          # the baseline used
    operation: str              # human-readable formula with unrounded inputs

    def share_of(self, net: float) -> float | None:
        """Contribution to a net change; can exceed 100% when other rows offset."""
        return None if net == 0 else self.diff / net * 100


def change(baseline: float, current: float) -> Change:
    diff = current - baseline
    pct = None if baseline == 0 else diff / baseline * 100
    return Change(baseline, current, diff, pct, baseline,
                  f"({current:g} - {baseline:g}) / {baseline:g} * 100" if baseline else f"{current:g} - {baseline:g}; baseline is 0, percent undefined")
