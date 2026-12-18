"""Deterministic answer builders (no LLM): every number comes from a tool result with evidence refs."""
from __future__ import annotations
import re
from dataclasses import dataclass, field, asdict
from investigator.domain.calc import change
from investigator.domain.evidence import Evidence
from investigator.tools.sales_store import SalesStore
from investigator.ingest import narrative
from investigator.ingest import recalls


@dataclass
class Derived:
    id: str
    operation: str
    inputs: list[str]          # evidence ids
    unit: str
    result: float | None       # unrounded
    display: str


@dataclass
class Claim:
    text: str
    status: str                # measured | attributed_by_company | contextual | unsupported
    evidence: list[str]
    derived: list[str] = field(default_factory=list)


@dataclass
class Answer:
    question: str
    direct_answer: str
    scope: dict
    claims: list[Claim] = field(default_factory=list)
    derived: dict[str, Derived] = field(default_factory=dict)
    evidence: dict[str, dict] = field(default_factory=dict)
    tables: list[dict] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    sections: list[dict] = field(default_factory=list)      # [{heading, text}]: short labelled paragraphs shown under the headline

    def ev(self, e: Evidence) -> str:
        self.evidence[e.id] = e.to_dict(); return e.id

    def add_derived(self, key: str, operation: str, inputs: list[Evidence], unit: str, result, display: str) -> str:
        ids = [self.ev(e) for e in inputs]
        self.derived[key] = Derived(key, operation, ids, unit, result, display); return key

    def to_dict(self) -> dict:
        return asdict(self)


def fmt(n: float) -> str:
    return f"{n:,.0f}"


def answer_ford_sequential(store: SalesStore) -> Answer:
    """Demo A and B: Ford U.S. sales Q2 -> Q3 2025 with the Y/Y figure shown alongside."""
    r = store.rank_changes("Ford", "2025Q2", "2025Q3")
    q3, q3py = store.total("Ford", "2025Q3"), store.total("Ford", "2024Q3")
    yoy = change(q3py.value, q3.value)
    a = Answer("Why did Ford sell fewer vehicles in the U.S. in Q3 2025?", "", {
        "company": "Ford", "geography": "United States", "metric": "U.S. sales (Ford 'sales', retail basis as reported)",
        "baseline": "2025 Q2", "current": "2025 Q3", "cutoff": None,
        "comparisons": ["sequential (Q2 to Q3 2025)", "year over year (Q3 2024 to Q3 2025)"]})
    seq = a.add_derived("seq_total", f"({fmt(r.total.current)} - {fmt(r.total.baseline)}) / {fmt(r.total.baseline)}",
                        list(r.total_evidence), "vehicles", r.total.diff, f"{r.total.diff:+,.0f} ({r.total.pct:+.1f}%)")
    yy = a.add_derived("yoy_total", f"({fmt(yoy.current)} - {fmt(yoy.baseline)}) / {fmt(yoy.baseline)}",
                       [q3py.evidence, q3.evidence], "vehicles", yoy.diff, f"{yoy.diff:+,.0f} ({yoy.pct:+.1f}%)")
    a.direct_answer = (f"Ford's U.S. sales were {fmt(r.total.current)} in Q3 2025 versus {fmt(r.total.baseline)} in Q2 2025, "
                       f"a decline of {fmt(abs(r.total.diff))} ({abs(r.total.pct):.1f}%) quarter over quarter. "
                       f"Year over year, Q3 sales rose {yoy.pct:.1f}% from {fmt(yoy.baseline)}. "
                       "The measured decline is sequential; the downloaded evidence so far measures where it came from, not why.")
    a.claims += [
        Claim(f"Ford U.S. sales: Q2 2025 {fmt(r.total.baseline)}, Q3 2025 {fmt(r.total.current)}.", "measured",
              [a.ev(e) for e in r.total_evidence]),
        Claim(f"Sequential change {r.total.diff:+,.0f} ({r.total.pct:+.1f}%).", "measured", [a.ev(e) for e in r.total_evidence], [seq]),
        Claim(f"Year over year Q3 2025 vs Q3 2024: {yoy.diff:+,.0f} ({yoy.pct:+.1f}%); published as +{q3.published_pct}%.",
              "measured", [a.ev(q3py.evidence), a.ev(q3.evidence)], [yy]),
    ]
    rows = []
    for i, c in enumerate(r.contributions + [], 1):
        key = a.add_derived(f"c:{c.entity_key}", f"{fmt(c.current)} - {fmt(c.baseline)}; share = diff / {fmt(r.total.diff)}",
                            [c.evidence_baseline, c.evidence_current], "vehicles", c.change.diff,
                            f"{c.change.diff:+,.0f}")
        rows.append({"rank": i, "model": c.label, "q2": c.baseline, "q3": c.current, "diff": c.change.diff,
                     "pct": c.change.pct, "share_of_net_pct": c.share_of_net_pct,
                     "evidence": [c.evidence_baseline.id, c.evidence_current.id], "derived": key})
        a.ev(c.evidence_baseline); a.ev(c.evidence_current)
    a.tables.append({"title": "Model rows ranked by unit change (Q2 to Q3 2025)", "rows": rows,
                     "model_sum": r.model_sum_change, "company_diff": r.total.diff, "residual": r.residual,
                     "offsets": [o.label for o in r.offsets]})
    top3 = r.contributions[:3]
    a.claims.append(Claim("Largest sequential declines by model line: " + "; ".join(
        f"{c.label} {c.change.diff:+,.0f} ({c.share_of_net_pct:.1f}% of net decline)" for c in top3) + ".",
        "measured", [a.ev(e) for c in top3 for e in (c.evidence_baseline, c.evidence_current)]))
    if r.offsets:
        a.claims.append(Claim("Offsets: " + "; ".join(f"{o.label} {o.change.diff:+,.0f}" for o in r.offsets) + ".", "measured",
                              [a.ev(e) for o in r.offsets for e in (o.evidence_baseline, o.evidence_current)]))
    a.claims.append(Claim(f"Disjoint model rows sum to {r.model_sum_change:+,.0f} against the published total change "
                          f"{r.total.diff:+,.0f}; residual {r.residual:+,.0f}.", "measured", [a.ev(e) for e in r.total_evidence]))
    a.gaps.append("Cause of the sequential decline is not established by these sales tables.")
    return a


def answer_gm_peer(store: SalesStore) -> Answer:
    """Demo D: GM U.S. deliveries Q2 -> Q3 2025, same geography and periods as Ford."""
    g = store.compare_peers(["GM", "Ford"], "2025Q2", "2025Q3")
    gm, fo = g["GM"], g["Ford"]
    a = Answer("Did GM's U.S. deliveries also fall from Q2 to Q3 2025?", "", {
        "company": "GM", "geography": "United States", "metric": "U.S. deliveries (GM reporting label: 'GM Vehicle Total')",
        "baseline": "2025 Q2", "current": "2025 Q3", "cutoff": None,
        "peer": f"Ford reports U.S. 'sales' ('{fo['label']}'); GM reports 'deliveries'. Both are U.S. quarterly figures as each company defines them."})
    ch = gm["change"]
    d = a.add_derived("gm_seq", f"({fmt(ch.current)} - {fmt(ch.baseline)}) / {fmt(ch.baseline)}", list(gm["evidence"]), "vehicles", ch.diff,
                      f"{ch.diff:+,.0f} ({ch.pct:+.1f}%)")
    fch = fo["change"]
    fd = a.add_derived("ford_seq", f"({fmt(fch.current)} - {fmt(fch.baseline)}) / {fmt(fch.baseline)}", list(fo["evidence"]), "vehicles",
                       fch.diff, f"{fch.diff:+,.0f} ({fch.pct:+.1f}%)")
    a.direct_answer = (f"Yes. GM's U.S. deliveries fell from {fmt(ch.baseline)} in Q2 2025 to {fmt(ch.current)} in Q3 2025, "
                       f"down {fmt(abs(ch.diff))} ({abs(ch.pct):.1f}%). Ford's U.S. sales fell {abs(fch.pct):.1f}% over the same two quarters. "
                       "Both fell sequentially, but two companies moving the same way does not by itself establish an industry-wide cause.")
    a.claims += [
        Claim(f"GM U.S. deliveries: Q2 2025 {fmt(ch.baseline)}, Q3 2025 {fmt(ch.current)}; {ch.diff:+,.0f} ({ch.pct:+.1f}%).", "measured",
              [a.ev(e) for e in gm["evidence"]], [d]),
        Claim(f"Ford U.S. sales over the same periods: {fch.diff:+,.0f} ({fch.pct:+.1f}%).", "measured",
              [a.ev(e) for e in fo["evidence"]], [fd]),
        Claim("Peer direction alone cannot establish an industry-wide cause.", "contextual", []),
    ]
    a.gaps.append("Industry-wide demand or pricing causes are not covered by the downloaded sales releases.")
    return a


AMOUNT_RX = re.compile(r"\$\s*([\d.,]+)\s*\W{0,3}\s*(million|billion)", re.I)


def bolt_passage():
    bl = narrative.html_blocks("gm-2022-10k-bolt.html")
    hits = [p for p in bl if p.text.startswith("Chevrolet Bolt Recall In July 2021")]
    return hits[0]


def answer_bolt(include_recall_rows: bool = True, passage=None, campaigns: dict | None = None) -> Answer:
    """Demo E: accrual vs receivable, with disclosed scope; recall records inspected for vehicle scope.

    passage: object with .text and .evidence(excerpt); campaigns: {campno: {rows, models, years, potaff, record_ids}} (DB path).
    """
    p = passage or bolt_passage()
    text = p.text
    amt = {}
    for m in re.finditer(r"(recorded a warranty accrual of|additional warranty accrual of|recognized a receivable of)\s*\$\s*([\d.,]+)\s*\W{0,3}\s*(million|billion)", text):
        v = float(m.group(2).replace(",", "")) * (1e6 if m.group(3).lower() == "million" else 1e9)
        amt[m.group(1)] = v
    initial = amt["recorded a warranty accrual of"]; extra = amt["additional warranty accrual of"]; recv = amt["recognized a receivable of"]
    a = Answer("How much did GM accrue when it expanded the Bolt recall in 2021, and what reimbursement did it recognize?", "", {
        "company": "GM", "geography": "global/consolidated (as disclosed)", "metric": "warranty accrual and receivable (accounting, not cash)",
        "scope": "All 2017-2022 model year Chevrolet Bolt EV and EUV recall; disclosed in the FY2022 10-K (filed 2023-01-31), describing 2021 events retrospectively",
        "cutoff": None})
    eid = a.ev(p.evidence(text[:400]))
    a.direct_answer = (f"When GM expanded the Bolt recall in August 2021 it recorded an additional warranty accrual of ${extra/1e9:.1f} billion in Q3 2021, "
                       f"on top of the ${initial/1e6:,.0f} million accrual recorded in Q2 2021. After the October 2021 agreement with LG, GM recognized a receivable of "
                       f"${recv/1e9:.1f} billion in Q3 2021 that substantially offsets the charges. The receivable is an amount owed by LG, not cash received. "
                       "The passage does not tie these amounts to any single NHTSA campaign ID.")
    a.claims += [
        Claim(f"Initial accrual: ${initial/1e6:,.0f} million (three months ended June 30, 2021).", "attributed_by_company", [eid]),
        Claim(f"Additional accrual on expansion to all 2017-2022 Bolt EV/EUV: ${extra/1e9:.1f} billion (three months ended September 30, 2021).", "attributed_by_company", [eid]),
        Claim(f"Receivable from LG recognized: ${recv/1e9:.1f} billion (three months ended September 30, 2021) - a receivable, not cash collected.", "attributed_by_company", [eid]),
        Claim("Amounts are disclosed at company scope for the whole recall population; they are not allocated to one campaign.", "contextual", [eid]),
    ]
    a.derived["amounts"] = Derived("amounts", "parsed from passage text", [eid], "USD",
                                   extra, f"initial={initial:,.0f}; additional={extra:,.0f}; receivable={recv:,.0f}")
    if include_recall_rows:
        camps = campaigns
        if camps is None:
            camps = {}
            for r in recalls.stream_rows({"CHEVROLET"}):
                if r["CAMPNO"] not in ("21V650000", "21V560000"):
                    continue
                c = camps.setdefault(r["CAMPNO"], {"rows": 0, "models": set(), "years": set(), "potaff": set(), "record_ids": []})
                c["rows"] += 1; c["models"].add(r["MODELTXT"]); c["years"].add(r["YEARTXT"]); c["potaff"].add(r["POTAFF"]); c["record_ids"].append(r["RECORD_ID"])
        for cid, c in sorted(camps.items()):
            ev = Evidence("recalls-post-2010.zip", "recalls-post-2010.zip@nhtsa", f"campaign:{cid}", None,
                          f"{cid}: {c['rows']} rows; models {sorted(c['models'])}; years {sorted(c['years'])}; POTAFF values {sorted(c['potaff'])}")
            a.claims.append(Claim(f"NHTSA campaign {cid}: models {', '.join(sorted(c['models']))}, model years {', '.join(sorted(c['years']))}; "
                                  f"POTAFF reported {', '.join(sorted(c['potaff']))} (not summed across {c['rows']} repeated rows).", "measured", [a.ev(ev)]))
    a.gaps.append("Per-campaign cost is not disclosed in the downloaded corpus; the accrual covers the recall program as a whole.")
    a.gaps.append("GM's FY2021 10-K (filed 2022-02-02) is not in the corpus; this answer cites the FY2022 10-K retrospective disclosure.")
    return a
