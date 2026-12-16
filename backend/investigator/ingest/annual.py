"""Annual U.S. sales by powertrain from the 'U.S. Sales by Type' table in Ford 10-K / annual-report text.

Printed layout: a header 'U.S. Sales U.S. Wholesales', a years line (e.g. '2022 2023 2022 2023'), then rows
Electric / Hybrid / Internal Combustion / Total with one number per year-column. Every column is reconciled (parts sum to the printed total).
"""
from __future__ import annotations
import re
from dataclasses import dataclass

ROWS = [("Electric Vehicles", "electric"), ("Hybrid Vehicles", "hybrid"), ("Internal Combustion Vehicles", "internal_combustion"), ("Total Vehicles", "total")]
NUM = r"(\d{1,3}(?:,\d{3})+|\d+)"


@dataclass
class AnnualRow:
    year: int
    basis: str
    powertrain: str
    value: float
    locator: str
    line: str


def parse_page(text: str, locator: str) -> tuple[list[AnnualRow], list[str]]:
    """Returns (rows, problems). Empty rows if the page has no such table."""
    i = text.find("U.S. Sales by Type")
    if i < 0 or "U.S. Wholesales" not in text[i:]:
        return [], []
    seg = text[i:]
    hdr = re.search(r"U\.S\. Sales\s+U\.S\. Wholesales\s*\n\s*((?:20\d\d\s*){2,6})\n", seg)
    if not hdr:
        return [], ["years header not found"]
    years = [int(y) for y in re.findall(r"20\d\d", hdr.group(1))]
    if len(years) % 2:
        return [], ["years header has an odd number of columns"]
    half = len(years) // 2
    rows: list[AnnualRow] = []; problems: list[str] = []
    for label, key in ROWS:
        m = re.search(rf"^{re.escape(label)}\s+((?:{NUM}\s*)+)$", seg[hdr.end():], re.M)
        if not m:
            return [], [f"row '{label}' not found"]
        nums = [float(n.replace(",", "")) for n in re.findall(NUM, m.group(1))]
        if len(nums) != len(years):
            return [], [f"row '{label}' has {len(nums)} numbers for {len(years)} columns"]
        line = m.group(0).strip()
        for j, v in enumerate(nums):
            rows.append(AnnualRow(years[j], "us_sales" if j < half else "us_wholesales", key, v, locator, line))
    for basis in ("us_sales", "us_wholesales"):
        for y in sorted({r.year for r in rows if r.basis == basis}):
            part = sum(r.value for r in rows if r.basis == basis and r.year == y and r.powertrain != "total")
            tot = next(r.value for r in rows if r.basis == basis and r.year == y and r.powertrain == "total")
            if part != tot:
                problems.append(f"{basis} {y}: parts {part:,.0f} != printed total {tot:,.0f}")
    return rows, problems


def extract(pages: list) -> tuple[list[AnnualRow], list[str]]:
    """Use the first page that carries the table (the 10-K body prints it once, summaries may repeat it)."""
    for p in pages:
        rows, problems = parse_page(p.text, p.locator)
        if rows or problems:
            return rows, problems
    return [], []
