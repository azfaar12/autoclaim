"""Coordinate-based extraction of U.S. sales tables (Ford release, GM deliveries).

Plain-text extraction scrambles these tables, so rows are rebuilt from word
coordinates: words -> rows by baseline -> columns by right-edge clusters.
Each observation keeps page, row index, column and bbox for evidence.
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field
from typing import Iterable
import pdfplumber

from investigator.core.config import corpus_dir
from investigator.domain.evidence import Evidence, source_version
from investigator.ingest.manifest import load_manifest

NUM_RE = re.compile(r"^\(?-?[\d,]*\.?\d+\)?$")
SPECIAL = {"-": "none_reported", "***.*": "not_meaningful", "N/A": "not_meaningful"}

COLUMNS = ["q_cur", "q_prev", "q_pct", "ytd_cur", "ytd_prev", "ytd_pct"]


@dataclass
class Cell:
    column: str
    status: str            # value | none_reported | not_meaningful
    value: float | None
    raw: str
    bbox: tuple[float, float, float, float]


@dataclass
class Row:
    page: int              # 1-based
    index: int             # row index on the page (0-based, text rows only)
    label: str
    cells: dict[str, Cell]
    top: float
    level: str = "unclassified"
    parent: str | None = None
    brand: str | None = None


@dataclass
class SalesTable:
    file: str
    sv: str                # source_version
    company: str
    basis: str             # us_sales | us_deliveries
    quarter: str           # e.g. 2025Q3
    cur_year: int
    layout_id: str
    rows: list[Row] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def evidence(self, row: Row, column: str | None = None) -> Evidence:
        loc = f"p{row.page}/r{row.index}" + (f"/{column}" if column else "")
        bbox = row.cells[column].bbox if column and column in row.cells else None
        return Evidence(self.file, self.sv, loc, bbox, row.label)


def _num(raw: str) -> float | None:
    s = raw.replace(",", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def _group_rows(words: list[dict], tol: float = 3.0) -> list[list[dict]]:
    rows: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if rows and abs(rows[-1][0]["top"] - w["top"]) <= tol:
            rows[-1].append(w)
        else:
            rows.append([w])
    return rows


def _is_value_token(t: str) -> bool:
    return bool(NUM_RE.match(t)) or t in SPECIAL


def _anchors(rows: list[list[dict]], min_x: float, ncols: int = 6, gap: float = 12.0) -> list[float]:
    """Cluster right edges of value-like tokens into ncols column anchors."""
    xs = sorted(w["x1"] for r in rows for w in r if _is_value_token(w["text"]) and w["x1"] >= min_x)
    clusters: list[list[float]] = []
    for x in xs:
        if clusters and x - clusters[-1][-1] <= gap:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    clusters = [c for c in clusters if len(c) >= 5]  # real columns have many entries
    anchors = [sum(c) / len(c) for c in clusters]
    if len(anchors) != ncols:
        raise ValueError(f"expected {ncols} column anchors, found {len(anchors)}: {anchors}")
    return anchors


def _extract_page(page, page_no: int, label_max_x: float, ncols: int = 6) -> list[Row]:
    words = page.extract_words()
    grouped = _group_rows(words)
    anchors = _anchors(grouped, label_max_x, ncols)
    first = anchors[0]
    rows: list[Row] = []
    idx = 0
    for g in grouped:
        g = sorted(g, key=lambda w: w["x0"])
        label_tokens, cells = [], {}
        for w in g:
            t = w["text"]
            # a value token sits at/after the first column's left side
            if _is_value_token(t) and w["x1"] >= first - 12 and w["x0"] > label_max_x - 5:
                col = min(range(ncols), key=lambda i: abs(anchors[i] - w["x1"]))
                name = COLUMNS[col]
                if t in SPECIAL:
                    cells[name] = Cell(name, SPECIAL[t], None, t, (w["x0"], w["top"], w["x1"], w["bottom"]))
                else:
                    cells[name] = Cell(name, "value", _num(t), t, (w["x0"], w["top"], w["x1"], w["bottom"]))
            else:
                label_tokens.append(t)
        if cells:
            rows.append(Row(page_no, idx, " ".join(label_tokens).strip(), cells, g[0]["top"]))
        elif label_tokens:
            rows.append(Row(page_no, idx, " ".join(label_tokens).strip(), {}, g[0]["top"]))
        idx += 1
    return rows


# ---------------- Ford ----------------
FORD_SUBTOTALS = {"Ford SUVs", "Ford Trucks", "Ford Cars", "Ford Brand", "Lincoln SUVs", "Lincoln Brand"}


def _classify_ford(rows: list[Row]) -> None:
    section = None
    pending: list[Row] = []
    for r in rows:
        lab = r.label
        up = lab.upper()
        if up.startswith("SALES BY PROPULSION"): section = "propulsion"; continue
        if up.startswith("SALES BY TYPE"): section = "type"; continue
        if up == "FORD BRAND": section = "ford"; pending = []; continue
        if up == "LINCOLN BRAND": section = "lincoln"; pending = []; continue
        if not r.cells:
            continue
        if section == "propulsion":
            r.level = "company_total" if lab == "Total vehicles" else "propulsion"
        elif section == "type":
            r.level = "company_total" if lab == "Total vehicles" else "vehicle_type"
        elif section in ("ford", "lincoln"):
            r.brand = section
            if lab in FORD_SUBTOTALS:
                r.level = "brand_total" if lab.endswith("Brand") else "segment_subtotal"
                r.parent = None
                pending = []
            elif lab.startswith("Memo:"):
                r.level = "memo"
            else:
                r.level = "model"
                pending.append(r)


def extract_ford(file: str, root=None) -> SalesTable:
    root = root or corpus_dir()
    entry = next(e for e in load_manifest(root)["files"] if e["file"] == file)
    with pdfplumber.open(root / file) as pdf:
        page_no = None
        for i, pg in enumerate(pdf.pages):
            t = pg.extract_text() or ""
            if "SALES BY PROPULSION" in t.upper():
                page_no = i; break
        if page_no is None:
            raise ValueError("Ford sales table page not found")
        page = pdf.pages[page_no]
        text = page.extract_text() or ""
        m = re.search(r"(Q[1-4])\s+(\d{4})\s+U\.S\.\s+SALES", text) or re.search(r"(Third|Second|First|Fourth) Quarter", text)
        qm = re.search(r"Q([1-4])\s+(\d{4})", text)
        fm = re.search(r"-(20\d\d)-q([1-4])\.pdf$", file)
        if fm:                                       # manifest file names carry the quarter; page headers vary between layouts
            quarter = f"{fm.group(1)}Q{fm.group(2)}"
        elif qm:
            quarter = f"{qm.group(2)}Q{qm.group(1)}"
        else:
            hdr = re.search(r"(Third|Second|First|Fourth)\s+Quarter", text)
            ym = re.search(r"FORD MOTOR COMPANY .*?(\d{4})", text) or re.search(r"\b(20\d\d)\b", text)
            quarter = f"{ym.group(1)}Q{ {'First':1,'Second':2,'Third':3,'Fourth':4}[hdr.group(1)] }"
        rows = _extract_page(page, page_no + 1, label_max_x=200)
    _classify_ford(rows)
    t = SalesTable(file, source_version(file, entry["sha256"], "sales_pdf"), "Ford", "us_sales", quarter,
                   int(quarter[:4]), "ford_us_sales_release_v1", rows)
    t.problems = reconcile(t)
    return t


# ---------------- GM ----------------
GM_BRANDS = ["Buick", "Cadillac", "Chevrolet", "GMC"]


def _classify_gm(rows: list[Row], cur_year: int) -> None:
    brand_idx = 0
    start = next((i for i, r in enumerate(rows)
                  if (r.cells.get("q_cur") and r.cells["q_cur"].value == cur_year
                      and r.cells.get("q_prev") and r.cells["q_prev"].value == cur_year - 1)), -1)
    end = next((i for i, r in enumerate(rows) if r.label.rstrip("*").strip() == "GM Vehicle Total"), len(rows))
    for i, r in enumerate(rows):
        if not r.cells or i <= start or i > end:
            if r.cells:
                r.level = "other"
            continue
        lab = r.label.rstrip("*").strip()
        if lab == "GM Vehicle Total":
            r.level = "company_total"; continue
        if re.match(r"^(Buick|Cadillac|Chevrolet|GMC) Total$", lab):
            r.level = "brand_total"; r.brand = lab.split()[0].lower(); brand_idx += 1; continue
        brand = GM_BRANDS[brand_idx].lower() if brand_idx < 4 else None
        r.brand = brand
        m = re.match(r"^(Silverado|Sierra) (HD|LD|MD|EV)$", lab)
        if m:
            r.level = "variant"; r.parent = m.group(1)
        elif lab.upper().startswith("TOTAL "):
            r.level = "model"  # TOTAL Silverado / TOTAL Sierra are the family rows
        else:
            r.level = "model"


def extract_gm(file: str, root=None) -> SalesTable:
    root = root or corpus_dir()
    entry = next(e for e in load_manifest(root)["files"] if e["file"] == file)
    with pdfplumber.open(root / file) as pdf:
        page = pdf.pages[0]
        text = page.extract_text() or ""
        qm = re.search(r"QUARTER\s+(\d)\s+(\d{4})", text)
        quarter = f"{qm.group(2)}Q{qm.group(1)}"
        rows = _extract_page(page, 1, label_max_x=200)
    # keep only table rows: from first row with values up to the GM total
    _classify_gm(rows, int(quarter[:4]))
    t = SalesTable(file, source_version(file, entry["sha256"], "sales_pdf"), "GM", "us_deliveries", quarter,
                   int(quarter[:4]), "gm_us_deliveries_v1", rows)
    t.problems = reconcile(t)
    return t


# ---------------- reconciliation ----------------
def _val(r: Row, col: str) -> float | None:
    c = r.cells.get(col)
    return c.value if c and c.status == "value" else None


def reconcile(t: SalesTable, cols: Iterable[str] = ("q_cur", "q_prev", "ytd_cur", "ytd_prev")) -> list[str]:
    """Disjoint model rows must sum to the published totals; report residuals."""
    problems: list[str] = []
    rows = [r for r in t.rows if r.cells]
    total = next(r for r in rows if r.level == "company_total")
    for col in cols:
        tot = _val(total, col)
        if t.company == "Ford":
            models = [r for r in rows if r.level == "model"]
            s = sum((_val(r, col) or 0) for r in models)
            if tot is not None and abs(s - tot) > 0.5:
                problems.append(f"{t.file} {col}: model sum {s:,.0f} vs total {tot:,.0f} (residual {tot - s:,.0f})")
            # subtotals
            groups: dict[tuple, list[Row]] = {}
            cur: list[Row] = []
            for r in rows:
                if r.level == "model": cur.append(r)
                elif r.level == "segment_subtotal":
                    st = _val(r, col)
                    ss = sum((_val(x, col) or 0) for x in cur)
                    if st is not None and abs(ss - st) > 0.5:
                        problems.append(f"{t.file} {col}: {r.label} models sum {ss:,.0f} vs {st:,.0f}")
                    cur = []
        else:
            models = [r for r in rows if r.level == "model"]
            s = sum((_val(r, col) or 0) for r in models)
            if tot is not None and abs(s - tot) > 0.5:
                problems.append(f"{t.file} {col}: model sum {s:,.0f} vs total {tot:,.0f} (residual {tot - s:,.0f}; total includes discontinued models)")
    return problems


def pct_check(t: SalesTable, tol: float = 0.15) -> list[str]:
    """Each row's published % change must match its own cur/prev values (catches mis-assigned cells)."""
    bad = []
    for r in t.rows:
        if r.level in ("other", "unclassified") or not r.cells:
            continue
        for a, b, p in (("q_cur", "q_prev", "q_pct"), ("ytd_cur", "ytd_prev", "ytd_pct")):
            ca, cb, cp = r.cells.get(a), r.cells.get(b), r.cells.get(p)
            if not (ca and cb and cp and ca.status == cb.status == cp.status == "value"):
                continue
            if not cb.value:
                continue
            calc = (ca.value / cb.value - 1) * 100
            if abs(calc - cp.value) > tol:
                bad.append(f"{t.file} p{r.page} '{r.label}' {a}/{b}: published {cp.value}% vs computed {calc:.1f}%")
    return bad
