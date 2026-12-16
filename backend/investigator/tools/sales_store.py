"""In-memory sales observations built from extracted tables, with typed query tools."""
from __future__ import annotations
import re
from dataclasses import dataclass, field
from investigator.domain.calc import Change, change
from investigator.core.config import corpus_dir
from investigator.domain.evidence import Evidence
from investigator.ingest import sales_pdf

PRIMARY_SALES_FILES = [
    "ford-us-sales-2025-q2.pdf", "ford-us-sales-2025-q3.pdf",
    "gm-us-deliveries-2025-q2.pdf", "gm-us-deliveries-2025-q3.pdf",
]
EXTRA_SALES_FILES = ["ford-us-sales-2024-q3.pdf"]


def slug(s: str) -> str:
    s = s.rstrip("*").strip().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def prev_year(q: str) -> str:
    return f"{int(q[:4]) - 1}{q[4:]}"


@dataclass
class Obs:
    company: str
    geography: str
    period: str            # 2025Q3
    period_type: str       # quarter | ytd
    basis: str
    level: str
    entity_key: str
    label: str
    brand: str | None
    value: float | None
    status: str
    source_column: str     # q_cur | q_prev | ytd_cur | ytd_prev
    published_pct: float | None
    evidence: Evidence
    layout_id: str


@dataclass
class Contribution:
    entity_key: str
    label: str
    baseline: float
    current: float
    change: Change
    share_of_net_pct: float | None
    evidence_baseline: Evidence
    evidence_current: Evidence


@dataclass
class RankResult:
    company: str
    metric: str
    unit: str
    baseline_period: str
    current_period: str
    total: Change
    total_evidence: tuple[Evidence, Evidence]
    contributions: list[Contribution]       # sorted by diff ascending (largest decline first)
    offsets: list[Contribution]             # positive contributors
    model_sum_change: float
    residual: float                         # total diff - sum of model diffs
    not_comparable: list[str]               # rows present in only one period
    problems: list[str] = field(default_factory=list)


class SalesStore:
    def __init__(self, files: list[str] | None = None, root=None):
        self.obs: list[Obs] = []
        self.tables: dict[str, sales_pdf.SalesTable] = {}
        self.problems: list[str] = []
        for f in files or PRIMARY_SALES_FILES:
            t = (sales_pdf.extract_ford if f.startswith("ford") else sales_pdf.extract_gm)(f, root)
            self.tables[f] = t
            self.problems += t.problems + sales_pdf.pct_check(t)
            self._load(t)

    def _load(self, t: sales_pdf.SalesTable) -> None:
        for r in t.rows:
            if not r.cells or r.level in ("other", "unclassified"):
                continue
            key = f"{t.company.lower()}:{r.level}:{slug(r.label)}"
            for col, period, ptype in (("q_cur", t.quarter, "quarter"), ("q_prev", prev_year(t.quarter), "quarter"),
                                        ("ytd_cur", t.quarter, "ytd"), ("ytd_prev", prev_year(t.quarter), "ytd")):
                c = r.cells.get(col)
                if not c:
                    continue
                pct_col = "q_pct" if col.startswith("q") else "ytd_pct"
                pc = r.cells.get(pct_col)
                self.obs.append(Obs(t.company, "US", period, ptype, t.basis, r.level, key, r.label.rstrip("*").strip(),
                                    r.brand, c.value, c.status, col,
                                    pc.value if (pc and pc.status == "value" and col.endswith("cur")) else None,
                                    t.evidence(r, col), t.layout_id))

    # ---- tools ----
    def get_sales(self, company: str, periods: list[str], level: str = "company_total",
                  period_type: str = "quarter", prefer_current_columns: bool = True) -> list[Obs]:
        """One compatible observation per (entity, period): prefer the release published for that period."""
        out: dict[tuple[str, str], Obs] = {}
        for o in self.obs:
            if o.company.lower() != company.lower() or o.level != level or o.period_type != period_type or o.period not in periods:
                continue
            k = (o.entity_key, o.period)
            cur = out.get(k)
            if cur is None or (o.source_column.endswith("cur") and not cur.source_column.endswith("cur")):
                out[k] = o
        return sorted(out.values(), key=lambda o: (o.entity_key, o.period))

    def total(self, company: str, period: str, period_type: str = "quarter") -> Obs:
        r = self.get_sales(company, [period], "company_total", period_type)
        if not r:
            raise LookupError(f"no {company} total for {period}")
        return r[0]

    def rank_changes(self, company: str, baseline: str, current: str, level: str = "model",
                     period_type: str = "quarter") -> RankResult:
        tb, tc = self.total(company, baseline, period_type), self.total(company, current, period_type)
        base = {o.entity_key: o for o in self.get_sales(company, [baseline], level, period_type)}
        cur = {o.entity_key: o for o in self.get_sales(company, [current], level, period_type)}
        contribs: list[Contribution] = []
        net = tc.value - tb.value
        notcomp = []
        for k in sorted(set(base) | set(cur)):
            if k not in base or k not in cur:
                notcomp.append(k); continue
            b, c = base[k], cur[k]
            if b.value is None or c.value is None:
                notcomp.append(k); continue
            ch = change(b.value, c.value)
            contribs.append(Contribution(k, c.label, b.value, c.value, ch, ch.share_of(net), b.evidence, c.evidence))
        contribs.sort(key=lambda x: x.change.diff)
        msum = sum(x.change.diff for x in contribs)
        res = net - msum
        return RankResult(company, "us_sales" if company == "Ford" else "us_deliveries", "vehicles", baseline, current,
                          change(tb.value, tc.value), (tb.evidence, tc.evidence), contribs,
                          [x for x in contribs if x.change.diff > 0][::-1], msum, res, notcomp)

    def compare_peers(self, companies: list[str], baseline: str, current: str) -> dict:
        out = {}
        for c in companies:
            b, cu = self.total(c, baseline), self.total(c, current)
            out[c] = {"basis": cu.basis, "label": cu.label, "change": change(b.value, cu.value),
                      "evidence": (b.evidence, cu.evidence)}
        return out
