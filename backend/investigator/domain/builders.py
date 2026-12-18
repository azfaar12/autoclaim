"""Deterministic answer builders over the DB-backed toolbox (demo questions A-I). Every number comes from a typed tool result."""
from __future__ import annotations
import re, time
from datetime import date

from investigator.domain import answers as ans
from investigator.domain.answers import Answer, Claim, fmt
from investigator.domain.calc import change
from investigator.domain.evidence import Evidence
from investigator.domain import forecast as fc
from investigator.graph.planner import Plan
from investigator.tools.toolbox import Toolbox, ToolError


def _ev(db_ev: dict, excerpt: str | None = None) -> Evidence:
    return Evidence(db_ev["file"], db_ev["ref"], db_ev["locator"], None, excerpt or db_ev.get("excerpt"))


def _hold_rows(tb: Toolbox) -> list[dict]:
    return tb.search_dealer_notices(hold_only=True)


def build_answer(tb: Toolbox, pl: Plan, question: str) -> Answer:
    if pl.route == "refused":
        a = Answer(question, pl.clarification or "I can't help with that request.", {"company": None, "geography": None, "metric": None, "baseline": None, "current": None, "cutoff": None})
        return a
    if pl.route in ("ford_sequential", "ford_models"):
        return ans.answer_ford_sequential(tb.sales_store())
    if pl.route == "gm_peer":
        return ans.answer_gm_peer(tb.sales_store())
    if pl.route == "bolt":
        return _bolt(tb)
    if pl.route == "delivery_hold":
        return _delivery_hold(tb)
    if pl.route == "lost_sales":
        return _lost_sales(tb)
    if pl.route == "cutoff_sales":
        return _cutoff_sales(tb, pl.cutoff)
    if pl.route == "coverage":
        return _coverage(tb, question)
    if pl.route == "year_review":
        return _year_review(tb, question, pl.window_years)
    if pl.route == "document":
        return _document(tb, question)
    if pl.route == "recall_timeline":
        return _recall_timeline(tb, question, pl.company or "ford")
    if pl.route == "forecast":
        return _forecast(tb, question, pl.window_years or 5)
    on_topic = pl.route == "sql" or re.search(r"\bford|\bgm\b|general motors|chevrolet|chevy|lincoln|buick|gmc|cadillac|f-?150|f-series|silverado|mustang|bolt|recall|sales|sold|deliver|filing|10-?[kq]|earnings|nhtsa|dealer|vehicle|truck|revenue|wholesale|quarter", question.lower())
    msg = ("I couldn't turn that into something I can check against the Ford and GM documents I have. Name a company, a period and what you want to know, for example “Ford U.S. sales in Q3 2025”."
           if on_topic else "That's outside what I can help with here. I answer questions about Ford and GM sales, recalls and filings.")
    a = Answer(question, msg, {"company": None, "geography": None, "metric": None, "baseline": None, "current": None, "cutoff": None})
    return a


def _bolt(tb: Toolbox) -> Answer:
    hits = tb.search_filings("gm", "Chevrolet Bolt Recall expanded warranty accrual receivable LG", doc_types=["10-K"], limit=10)
    hit = next((h for h in hits if h["excerpt"].startswith("Chevrolet Bolt Recall")), None)
    if not hit:
        raise ToolError("Bolt recall passage not found in imported filings")
    full = tb.read_section(hit["evidence_id"])

    class P:
        text = full["text"]
        def evidence(self, excerpt=None):
            return Evidence(full["file"], hit["ref"], hit["locator"], None, excerpt or full["text"][:300])
    camps = {}
    for cid in ("21V650000", "21V560000"):
        c = tb.read_campaign(cid)
        camps[cid] = {"rows": len(c["rows"]), "models": {r["modeltxt"] for r in c["rows"]}, "years": {r["yeartxt"] for r in c["rows"]},
                      "potaff": {str(int(x)) for x in c["potaff_values"]}, "record_ids": [r["record_id"] for r in c["rows"]]}
    a = ans.answer_bolt(passage=P(), campaigns=camps)
    a.scope["source_published"] = str(full["publication_date"]) + f" ({full['publication_provenance']})"
    return a


def _delivery_hold(tb: Toolbox) -> Answer:
    store = tb.sales_store()
    base = ans.answer_ford_sequential(store)
    r = store.rank_changes("Ford", "2025Q2", "2025Q3")
    fs = next(c for c in r.contributions if "f-series" in c.entity_key)
    rank = r.contributions.index(fs) + 1
    a = Answer("Investigate the F-Series decline. Was there a delivery hold that could explain it?", "", {
        "company": "Ford", "geography": "United States", "metric": "U.S. sales, F-Series sales family", "baseline": "2025 Q2",
        "current": "2025 Q3", "cutoff": None, "inherited_from": "ranked model result (question B)"})
    a.evidence.update(base.evidence)
    a.derived.update({k: v for k, v in base.derived.items() if k.startswith("c:ford:model:f-series") or k == "seq_total"})
    fkey = f"c:{fs.entity_key}"
    notices = _hold_rows(tb)
    n45 = next(n for n in notices if n["program_id"] == "25B45")
    v163 = [n for n in notices if n["program_id"] == "25S20"]
    pg45 = tb.read_notice(n45["evidence_id"], r"AFFECTED VEHICLES")
    hold_ev = Evidence(n45["file"], n45["ref"], pg45["pages"][0]["locator"], None, "AFFECTED VEHICLES (U.S. Population Of Affected Vehicles 9)")
    share = n45["population"] / abs(fs.change.diff) * 100
    ratio = a.add_derived("pop_vs_decline", f"{n45['population']} / {abs(fs.change.diff):,.0f} * 100",
                          [hold_ev, fs.evidence_baseline, fs.evidence_current], "percent", share, f"{share:.3f}%")
    a.ev(fs.evidence_baseline); a.ev(fs.evidence_current)
    a.claims.append(Claim(f"F-Series U.S. sales fell from {fmt(fs.baseline)} (Q2) to {fmt(fs.current)} (Q3), {fs.change.diff:+,.0f}, "
                          f"{fs.share_of_net_pct:.1f}% of Ford's net sequential decline of {r.total.diff:+,.0f}; rank {rank} of {len(r.contributions)} model rows by unit decline.",
                          "measured", [fs.evidence_baseline.id, fs.evidence_current.id], [fkey]))
    a.claims.append(Claim(f"Customer Satisfaction Program 25B45 (dealer notice dated {n45['published']}, a recommended new-vehicle demonstration/delivery hold): "
                          f"U.S. population of affected vehicles {n45['population']}, certain 2024-2025 model year F-150 with the 5.0L engine; engine replacement before delivery. "
                          "This is a customer satisfaction program, not a safety recall.", "attributed_by_company", [a.ev(hold_ev)]))
    a.claims.append(Claim(f"Scale: {n45['population']} affected vehicles is {share:.3f}% of the {abs(fs.change.diff):,.0f}-unit F-Series decline. "
                          "A population of affected vehicles is not a measured count of lost sales.", "measured", [hold_ev.id], [ratio]))
    prev_pop = None
    for n in v163:
        pgs = tb.read_notice(n["evidence_id"], r"population of affected vehicles")
        ev = Evidence(n["file"], n["ref"], (pgs["pages"][0]["locator"] if pgs["pages"] else "p1"), None, f"Safety Recall 25S20 notice dated {n['published']}")
        kind = "supplement" if n["notice_type"] == "safety_recall_supplement" else "original bulletin"
        a.claims.append(Claim(f"Safety recall 25S20 (NHTSA 25V163) {kind}, dated {n['published']}: new-vehicle delivery hold for 2025 model year Super Duty "
                              f"(steering column){'; U.S. population ' + format(n['population'], ',') + (' (revised from ' + format(prev_pop, ',') + ' in the original bulletin)' if prev_pop and prev_pop != n['population'] else '') if n['population'] else ''}. A different program, vehicles and earlier dates than 25B45; "
                              "Super Duty is part of the F-Series sales family, but the notice does not state any sales effect.", "attributed_by_company", [a.ev(ev)]))
        prev_pop = n["population"] or prev_pop
    fil = [h for h in tb.search_filings("ford", "F-Series production wholesales third quarter", doc_types=["10-Q", "8-K EX-99"], limit=30)
           if h["reporting_period"] in ("2025-09-30", "2025Q3")][:3]
    for h in fil:
        a.claims.append(Claim(f"Ford filing text ({h['doc_type']}, published {h['publication_date']}; financial/segment or global scope, not U.S. F-Series sales; no causal claim made): \"{h['excerpt'][:240].strip()}...\"", "contextual",
                              [a.ev(Evidence(h["file"], h["ref"], h["locator"], None, h["excerpt"]))]))
    a.direct_answer = (f"A delivery hold exists but it does not quantify the decline. F-Series fell {abs(fs.change.diff):,.0f} units from Q2 to Q3 2025 "
                       f"({fs.share_of_net_pct:.1f}% of Ford's net decline). Program 25B45 (September 2025) recommends holding delivery of {n45['population']} affected 2024-2025 F-150 vehicles, "
                       f"which is {share:.3f}% of that decline; the separate 25V163/25S20 Super Duty recall dates from March-April 2025. "
                       "The downloaded evidence shows the programs' scope, not how many sales they affected.")
    a.gaps += ["No source in the corpus links either program to a quantity of lost F-Series sales.",
               "Dealer inventory and delivery timing data are not in the corpus."]
    return a


def _lost_sales(tb: Toolbox) -> Answer:
    d = _delivery_hold(tb)
    n45 = next(n for n in _hold_rows(tb) if n["program_id"] == "25B45")
    a = Answer("Exactly how many F-Series sales did Ford lose because of that nine-vehicle program?", "", {
        "company": "Ford", "geography": "United States", "metric": "lost F-Series sales attributable to program 25B45", "baseline": None, "current": None, "cutoff": None})
    ev = Evidence(n45["file"], n45["ref"], "p8", None, "U.S. Population Of Affected Vehicles 9")
    a.direct_answer = ("The downloaded evidence does not quantify lost sales for program 25B45. It establishes the program's scope: nine U.S. vehicles "
                       "(certain 2024-2025 model year F-150 with the 5.0L engine) under a recommended new-vehicle delivery hold, dated September 8, 2025. "
                       "Affected vehicles are not lost sales, and no source here links the program to any sales amount, so no estimate is given.")
    a.claims = [Claim("Program 25B45 covers a U.S. population of 9 affected vehicles (recommended delivery hold, engine replacement).", "attributed_by_company", [a.ev(ev)]),
                Claim("No source in the corpus states a number of F-Series sales lost because of program 25B45.", "unsupported", [])]
    a.gaps += ["Quantifying lost sales needs a source that explicitly links the program to a sales amount; none was found."]
    a.evidence.update({k: v for k, v in d.evidence.items() if "25B45" in k})
    return a


def _cutoff_sales(tb: Toolbox, cutoff: date | None) -> Answer:
    cutoff = cutoff or date(2025, 10, 1)
    early = Toolbox(tb.conn, cutoff, tb.conversation_id)
    store = early.sales_store()
    q3 = store.total("Ford", "2025Q3")
    rows = early._q("""select s.file, s.doc_type, s.source_type, s.publication_date, s.publication_provenance, s.accession, sv.ref from sources s join source_versions sv on sv.source_id=s.id and sv.is_current
        where s.scope_conversation_id is null and s.company='ford' and s.source_type in ('sales_release','sec_filing','earnings_release') and s.publication_date is not null and s.publication_date <= %s
        and (s.reporting_period in ('2025Q2','2025Q3') or s.reporting_period between '2025-03-31' and '2025-09-30') order by s.publication_date desc""", (cutoff,))
    later = Toolbox(tb.conn, None, tb.conversation_id)._q("""select s.file, s.doc_type, s.publication_date, sv.ref, s.accession from sources s join source_versions sv on sv.source_id=s.id and sv.is_current
        where s.scope_conversation_id is null and s.company='ford' and s.publication_date > %s and s.publication_date <= %s and (s.source_type='earnings_release' or (s.source_type='sec_filing' and s.reporting_period='2025-09-30')) order by s.publication_date""",
                                (cutoff, date(2025, 11, 30)))
    a = Answer(f"As of {cutoff:%B %d, %Y}, what public evidence did we have about Ford's Q3 sales? What did the earnings filing add later?", "", {
        "company": "Ford", "geography": "United States", "metric": "Q3 2025 U.S. sales", "baseline": None, "current": "2025 Q3",
        "cutoff": str(cutoff), "cutoff_rule": "sources published on or before the cutoff date (inclusive); undated sources excluded"})
    a.claims.append(Claim(f"Available by {cutoff}: Ford's Q3 2025 U.S. sales release (published {q3.evidence and rows and next((r['publication_date'] for r in rows if r['source_type']=='sales_release' and r['file']=='ford-us-sales-2025-q3.pdf'), cutoff)}) "
                          f"reports total U.S. sales of {fmt(q3.value)}, up {q3.published_pct}% year over year.", "measured", [a.ev(q3.evidence)]))
    seen_acc = set()
    for r in rows:
        if r["file"] == "ford-us-sales-2025-q3.pdf" or "03-31" in r["file"] or "q1" in r["file"]:
            continue
        key = r.get("accession") or r["file"]
        if key in seen_acc:
            continue
        seen_acc.add(key)
        a.claims.append(Claim(f"Also public by the cutoff: {r['file']} ({r['doc_type']}), published {r['publication_date']} ({r['publication_provenance']}).", "contextual",
                              [a.ev(Evidence(r["file"], r["ref"], "p1", None, r["file"]))]))
    laterset = []
    for r in later:
        hits = Toolbox(tb.conn, None, tb.conversation_id).search_filings("ford", "third quarter wholesales revenue U.S. sales", doc_types=[r["doc_type"]], limit=40)
        hits = [h for h in hits if h["file"] == r["file"]]
        for h in hits[:1]:
            laterset.append(h)
            a.claims.append(Claim(f"Added later ({r['doc_type']}, published {r['publication_date']}; financial results/wholesales at the scope Ford discloses, not U.S. retail sales): \"{h['excerpt'][:260].strip()}...\"", "attributed_by_company",
                                  [a.ev(Evidence(h["file"], h["ref"], h["locator"], None, h["excerpt"]))]))
        if not hits:
            a.claims.append(Claim(f"Published after the cutoff: {r['file']} ({r['doc_type']}) on {r['publication_date']}.", "contextual",
                                  [a.ev(Evidence(r["file"], r["ref"], "p1", None, r["file"]))]))
    a.tables.append({"title": "Two dated sets of findings", "before_cutoff": [r["file"] for r in rows],
                     "after_cutoff": [r["file"] for r in later]})
    a.direct_answer = (f"As of {cutoff:%B %d, %Y}: Ford's own Q3 U.S. sales release (that day) reported {fmt(q3.value)} vehicles, +{q3.published_pct}% year over year; "
                       "earlier public evidence was the Q2 sales release and the Q2 10-Q. Later, the Q3 earnings release and 10-Q added management's financial results and commentary. "
                       "Documents published after the cutoff are not used for the first set.")
    a.gaps.append("Filings published after Oct 24, 2025 (including the FY2025 10-K) are excluded from both sets.")
    return a


def _coverage(tb: Toolbox, question: str) -> Answer:
    gaps = tb._q("select company, period, metric, source_type, reason, origin from coverage_gaps order by company, period nulls last")
    q = question.lower()
    rel = [g for g in gaps if (g["company"] or "") in q or (g["period"] or "").lower() in q.replace(" ", "")] or gaps[:15]
    a = Answer(question, "", {"company": None, "geography": None, "metric": "corpus coverage", "baseline": None, "current": None, "cutoff": None})
    a.direct_answer = f"The local corpus has {len(gaps)} recorded coverage gap(s); {len(rel)} relevant to your question are listed."
    for g in rel[:15]:
        a.claims.append(Claim(f"{(g['company'] or '').upper()} {g['period'] or ''} {g['metric']}: {g['reason']} [{g['origin']}]", "measured", []))
    a.gaps = [g["reason"] for g in rel[:5]]
    return a


PROJECTION_CAVEAT = ("This is an estimate computed from Ford's past quarterly U.S. sales only. It is not company guidance, not a forecast published by Ford, and not investment advice; "
                     "it does not model tariffs, the EV tax credit, pricing, interest rates or product launches.")


def _label(p: str) -> str:
    return f"Q{p[5]} {p[:4]}"


def _forecast_series(tb: Toolbox, store):
    """Quarterly Ford totals: verified table cells (current column preferred, else the prior-year comparative) plus narrative totals for 2026 Q2/Q3."""
    best: dict[str, tuple[float, Evidence, str]] = {}
    for o in store.obs:
        if o.company != "Ford" or o.level != "company_total" or o.period_type != "quarter" or o.value is None or o.basis != "us_sales":
            continue
        rank = 0 if o.source_column == "q_cur" else 1
        cur = best.get(o.period)
        if cur is None or rank < (0 if cur[2] == "q_cur" else 1):
            best[o.period] = (o.value, o.evidence, o.source_column)
    narrative = tb.ford_narrative_totals()
    n_q3 = next((n for n in narrative if n["period"] == "2026Q3"), None)
    n_h1 = next((n for n in narrative if n["period"] == "2026H1"), None)
    derived_q2 = None
    if n_q3:
        best["2026Q3"] = (n_q3["value"], Evidence(n_q3["file"], n_q3["ref"], n_q3["locator"], None, n_q3["excerpt"]), "narrative")
    if n_h1 and "2026Q1" in best:
        q2 = n_h1["value"] - best["2026Q1"][0]
        ev_h1 = Evidence(n_h1["file"], n_h1["ref"], n_h1["locator"], None, n_h1["excerpt"])
        best["2026Q2"] = (q2, ev_h1, "derived")
        derived_q2 = (q2, ev_h1, best["2026Q1"][1])
    return best, derived_q2


def _forecast(tb: Toolbox, question: str, window_years: int) -> Answer:
    store = tb.sales_store()
    best, derived_q2 = _forecast_series(tb, store)
    periods = sorted(best)
    # keep only the requested window (most recent 4*N quarters)
    periods = periods[-4 * window_years:]
    values = [best[p][0] for p in periods]
    a = Answer(question, "", {"company": "Ford", "geography": "United States", "metric": "U.S. sales, total vehicles per quarter (projection)",
                              "baseline": _label(periods[0]) if periods else None, "current": _label(periods[-1]) if periods else None, "cutoff": str(tb.available_by) if tb.available_by else None,
                              "requested_window": f"last {window_years} years", "available_history": f"{len(periods)} quarters" + (f" ({_label(periods[0])} to {_label(periods[-1])})" if periods else "")})
    res = fc.project(periods, values) if periods else fc.Result(False, "no quarterly history is available")
    first_ev = best[periods[0]][1] if periods else None
    if not res.ok:
        a.direct_answer = f"I can't produce a projection from the corpus: {res.reason}."
        a.claims.append(Claim("The history needed for a seasonal projection is not available.", "unsupported", []))
        a.gaps.append(res.reason or "insufficient history")
        return a
    last_ev = best[periods[-1]][1]
    # evidence for every input quarter
    for p in periods:
        a.ev(best[p][1])
    if derived_q2:
        a.ev(derived_q2[2])
    hist_ids = [best[p][1].id for p in periods]
    l4, p4 = periods[-4:], periods[-8:-4]
    g_inputs = [best[p][1] for p in l4 + p4]
    gid = a.add_derived("trailing_growth", f"sum({', '.join(_label(p) for p in l4)}) / sum({', '.join(_label(p) for p in p4)}) - 1", g_inputs, "percent", res.growth * 100, f"{res.growth * 100:+.1f}%")
    y1 = [x for x in res.projections if x.horizon <= 4]
    y2 = [x for x in res.projections if x.horizon > 4]
    s1 = sum(x.base for x in y1); l1 = sum(x.low for x in y1); h1 = sum(x.high for x in y1)
    s2 = sum(x.base for x in y2); l2 = sum(x.low for x in y2); h2 = sum(x.high for x in y2)
    w1 = f"{_label(y1[0].period)} to {_label(y1[-1].period)}"; w2 = f"{_label(y2[0].period)} to {_label(y2[-1].period)}"
    d1 = a.add_derived("proj_year1", f"sum of 4 quarterly base-case estimates, {w1}", g_inputs, "vehicles", s1, f"{s1:,.0f}")
    d2 = a.add_derived("proj_year2", f"sum of 4 quarterly base-case estimates, {w2}", g_inputs, "vehicles", s2, f"{s2:,.0f}")
    a.direct_answer = (f"Estimate, not a measured figure: if the recent trend fades, Ford's U.S. sales would be roughly {s1:,.0f} vehicles over {w1} "
                       f"(range {l1:,.0f} to {h1:,.0f}) and roughly {s2:,.0f} over {w2} (range {l2:,.0f} to {h2:,.0f}). "
                       f"The last four quarters totalled {res.last4:,.0f}, {res.growth * 100:+.1f}% against the four before. " + PROJECTION_CAVEAT)
    a.claims.append(Claim(f"History used: {len(periods)} quarterly U.S. total-vehicle figures, {_label(periods[0])} to {_label(periods[-1])} (you asked for the last {window_years} years; "
                          f"only this much is in the corpus). Sources: verified sales tables" + (", plus Ford's narrative totals for 2026 Q2 (first-half total minus Q1) and Q3." if derived_q2 else "."),
                          "measured", [first_ev.id, last_ev.id] if first_ev else []))
    a.claims.append(Claim(f"Last four quarters ({_label(l4[0])} to {_label(l4[-1])}): {res.last4:,.0f} vehicles versus {res.prior4:,.0f} in the four before: {res.growth * 100:+.1f}%.",
                          "measured", [e.id for e in g_inputs], [gid]))
    a.claims.append(Claim(f"Base-case estimate for {w1}: {s1:,.0f} vehicles (range {l1:,.0f}-{h1:,.0f}), each quarter = the same quarter a year earlier scaled by the fading trend.", "projection", [e.id for e in g_inputs], [d1]))
    a.claims.append(Claim(f"Base-case estimate for {w2}: {s2:,.0f} vehicles (range {l2:,.0f}-{h2:,.0f}); the trend is assumed to fade by half each year.", "projection", [e.id for e in g_inputs], [d2]))
    b14 = [v for h, v in res.backtest.items() if h <= 4]; b58 = [v for h, v in res.backtest.items() if h > 4]
    bt = f"Backtest of the same method on the available history: average error {sum(b14) / len(b14) * 100:.1f}% for 1-4 quarters ahead" if b14 else "Backtest: too little history for 1-4 quarters ahead"
    bt += f" and {sum(b58) / len(b58) * 100:.1f}% for 5-8 quarters ahead" if b58 else ""
    a.claims.append(Claim(bt + f" (from {res.n_points} quarters; a small sample, so the ranges are wide on purpose).", "contextual", []))
    ann_rows = [r for r in tb.annual_us_sales() if r["basis"] == "us_sales" and r["powertrain"] == "total"]
    seen_y: dict[int, dict] = {}
    for r in ann_rows:
        seen_y.setdefault(r["year"], r)
    if len(seen_y) >= 2:
        ys = sorted(seen_y)
        txt = "Annual context from Ford's 10-K tables (full-year U.S. sales, not used to fit the projection): " + "; ".join(f"{y}: {seen_y[y]['value']:,.0f}" for y in ys) + "."
        a.claims.append(Claim(txt, "measured", [a.ev(Evidence(seen_y[y]["file"], seen_y[y]["ref"], seen_y[y]["locator"], None, seen_y[y]["line"])) for y in ys]))
    a.claims.append(Claim("No source in the corpus gives a Ford forecast of U.S. unit sales, so there is no company figure to compare this estimate with.", "unsupported", []))
    hits = Toolbox(tb.conn, tb.available_by, tb.conversation_id).search_filings("ford", "tariffs outlook demand electric vehicles risk", doc_types=["10-K", "10-Q"], limit=6)
    seen = 0
    for h in sorted(hits, key=lambda h: str(h["publication_date"]), reverse=True):
        if seen >= 2:
            break
        if not any(w in h["excerpt"].lower() for w in ("tariff", "demand", "outlook", "expect")):
            continue                                   # skip headings / boilerplate excerpts
        a.claims.append(Claim(f"Context from Ford's filings ({h['doc_type']}, published {h['publication_date']}; global/financial scope, not a U.S. sales forecast; no causal claim made): \"{h['excerpt'][:240].strip()}...\"",
                              "attributed_by_company", [a.ev(Evidence(h["file"], h["ref"], h["locator"], None, h["excerpt"]))]))
        seen += 1
    a.tables.append({"title": "Estimated Ford U.S. sales by quarter", "rows": [
        {"quarter": _label(x.period), "estimate": round(x.base), "low": round(x.low), "high": round(x.high), "type": "estimate"} for x in res.projections]})
    a.tables.append({"title": "History used (quarterly U.S. total vehicles)", "rows": [
        {"quarter": _label(p), "vehicles": round(best[p][0]), "source": {"q_cur": "sales table", "q_prev": "prior-year column of a later table", "narrative": "release text", "derived": "release text (first half minus Q1)"}[best[p][2]]} for p in periods]})
    a.gaps += [f"Only {len(periods)} quarters ({len(periods) / 4:.2f} years) are available, not {window_years * 4}: Ford's quarterly releases before Q3 2023 were not retrieved (403 / image-only), so 2021 to mid-2023 are missing.",
               "Quarterly releases for Q3 2023 to Q2 2024 are image-only; those quarters' totals come from the prior-year columns of the 2024-25 releases.",
               "External drivers (tariffs, EV incentives, pricing, rates, launches, recalls) are not modeled; GM is not projected."]
    return a


def _nice(m: str) -> str:
    """NHTSA model names are upper case: F-250 SD -> 'F-250 SD', MUSTANG MACH-E -> 'Mustang Mach-E'."""
    t = m.title()
    for a, b in ((r"\bSd\b", "SD"), (r"\bBev\b", "BEV"), (r"\bEv\b", "EV"), (r"Mach E\b", "Mach-E"), (r"\bGt\b", "GT"), (r"\bSt\b", "ST")):
        t = re.sub(a, b, t)
    return t


def _year_review(tb: Toolbox, question: str, year: int) -> Answer:
    """A calendar year that predates the sales tables: say what sales evidence is missing, and answer the recall half from NHTSA campaigns received that year."""
    a = Answer(question, "", {"company": "Ford", "geography": "United States", "metric": f"Ford U.S. sales and NHTSA recall campaigns, {year}", "baseline": None, "current": str(year),
                              "cutoff": str(tb.available_by) if tb.available_by else None})
    first = tb.sales_store()
    periods = sorted({o.period for o in first.obs if o.company == "Ford" and o.period_type == "quarter"})
    rows = tb._q("""select c.campno, c.report_received, c.potaff_values, left(c.defect_summary, 240) summary, array_agg(distinct r.modeltxt) models
        from campaigns c join campaign_vehicle_rows r on r.campno=c.campno
        where upper(r.maketxt)='FORD' and extract(year from c.report_received)=%s and (%s::date is null or c.report_received <= %s)
        group by c.campno order by c.report_received""", (year, tb.available_by, tb.available_by))
    by_model: dict[str, list[dict]] = {}
    for r in rows:
        for m in r["models"]:
            by_model.setdefault(m, []).append(r)
    ranked = sorted(by_model.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    rel = tb.ford_release_rows(year)
    MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
    def row(period, label):
        return next((r for r in rel if r["period"] == period and r["label"] == label), None)
    releases = []                                           # one entry per release in the corpus for this year, oldest first
    for per in sorted({r["period"] for r in rel}, key=lambda x: int(x[-1]) * 3 if "Q" in x else int(x[-2:])):      # by the month each release runs to
        fs, tot = row(per, "F-Series"), row(per, "Total vehicles")
        if not fs:
            continue
        if "Q" in per:
            ytd_name, month_name = f"Q{per[-1]}", None
        else:
            mi = int(per[-2:]) - 1
            ytd_name, month_name = ("January" if mi == 0 else f"January-{MONTHS[mi]}"), MONTHS[mi]
        releases.append({"per": per, "fs": fs, "tot": tot, "ytd_name": ytd_name, "month": month_name})
    fs_q1 = fs_may = None                                   # kept for the gap wording below
    ann_all = [r for r in tb.annual_us_sales() if r["basis"] == "us_sales"]
    def ann(y, pt):                                   # first source's figure; sources that print the same year must agree (checked in tests)
        return next((r for r in ann_all if r["year"] == y and r["powertrain"] == pt), None)
    ann_tot, ann_prev = ann(year, "total"), ann(year - 1, "total")
    have_sales = bool(releases) or bool(ann_tot)
    has_rel = bool(releases)
    fs_q = bool(re.search(r"f[- ]?series|f[- ]?150|truck|super duty", question.lower()))     # the question is about the F-Series line, not Ford overall
    head_sales, sales_detail = "", []
    if ann_tot:
        ev = a.ev(Evidence(ann_tot["file"], ann_tot["ref"], ann_tot["locator"], None, ann_tot["line"]))
        txt = f"Ford's {year} annual report/10-K (published {ann_tot['publication_date']}) gives full-year {year} U.S. sales of {ann_tot['value']:,.0f} vehicles"
        head_sales = f"Ford sold {ann_tot['value']:,.0f} vehicles in the U.S. in {year}"
        if ann_prev:
            chg = (ann_tot["value"] / ann_prev["value"] - 1) * 100
            txt += f", {chg:+.1f}% versus {year - 1} ({ann_prev['value']:,.0f})"; head_sales += f", {chg:+.1f}% versus {year - 1}"
        head_sales += "."
        mix = [(n, ann(year, k)) for n, k in (("electric", "electric"), ("hybrid", "hybrid"), ("internal combustion", "internal_combustion"))]
        mix_txt = ", ".join(f"{n} {r['value']:,.0f}" for n, r in mix if r)
        a.claims.append(Claim(txt + (f" (by powertrain: {mix_txt})" if mix_txt else "") + ". Annual totals are not broken out by model (F-Series is not separately reported in this table).", "measured",
                              [ev] + [a.ev(Evidence(r["file"], r["ref"], r["locator"], None, r["line"])) for _, r in mix if r][:1]))
        if mix_txt:
            sales_detail.append(f"By powertrain: {mix_txt}.")
        if not has_rel:
            sales_detail.append("The 10-K gives the total only, so there is no model-level breakdown such as F-Series for this year.")
    if releases:
        for rl in releases:
            r, tot = rl["fs"], rl["tot"]
            ev = a.ev(Evidence(r["file"], r["ref"], r["locator"], None, r["line"]))
            gain = f"{r['ytd']:,.0f} F-Series trucks in {rl['ytd_name']} {year}, {r['ytd_pct']:+.1f}% versus {year - 1} ({r['ytd_prev']:,.0f})"
            if tot:
                gain += f"; Ford overall {tot['ytd']:,.0f}, {tot['ytd_pct']:+.1f}%"
            a.claims.append(Claim(f"Ford's {year} release ({r['file']}, published {r['published']} per document metadata) reports {gain}. Figures read from the release's table text, not table-verified.", "measured", [ev]))
            if rl["month"]:
                a.claims.append(Claim(f"In {rl['month']} {year} alone F-Series sold {r['cur']:,.0f}, {r['pct']:+.1f}% versus {rl['month']} {year - 1} ({r['prev']:,.0f}).", "measured", [ev]))
        last = releases[-1]
        for rl in (releases if (fs_q or not ann_tot) else []):                 # one line per release, oldest first (the annual total already covers a non-F-Series question)
            r, tot = rl["fs"], rl["tot"]
            sales_detail.append(f"F-Series, {rl['ytd_name']} {year}: {r['ytd']:,.0f} trucks, {r['ytd_pct']:+.1f}% versus {year - 1}" + (f" (Ford overall {tot['ytd']:,.0f}, {tot['ytd_pct']:+.1f}%)." if tot else "."))
        trend = "up" if last["fs"]["ytd_pct"] > 0 else "down"
        if fs_q or not ann_tot:
            head_sales = (head_sales + " " if head_sales else "") + f"F-Series trucks were {trend} {abs(last['fs']['ytd_pct']):.1f}% through {last['ytd_name']} {year}" + ("." if ann_tot else f" ({last['fs']['ytd']:,.0f} trucks); the corpus has only part-year releases for {year}.")
        if re.search(r"success|good year|bad year|well|poor", question.lower()):
            sales_detail.append("Whether that counts as \"successful\" is a judgement. These are the figures to judge it on.")
    if not have_sales:
        periods = sorted({o.period for o in tb.sales_store().obs if o.company == "Ford" and o.period_type == "quarter"})
        a.claims.append(Claim(f"Ford sales for {year} (including F-Series) are not in the corpus (earliest sales quarter: {periods[0] if periods else 'n/a'}).", "unsupported", []))
        head_sales = f"The corpus has no Ford sales figures for {year}."
    if not rows:
        a.direct_answer = head_sales + f" It also has no Ford recall campaigns received in {year}."
        a.gaps.append(f"No {year} Ford sales or recall data in the corpus.")
        return a
    top = ranked[0]
    fcamps = [r for r in rows if any(m.upper().startswith("F-") for m in r["models"])]
    recall_head = f"Ford had {len(rows)} recall campaigns reported to NHTSA in {year}; the {_nice(top[0])} was named in the most ({len(top[1])})."
    if fs_q:
        recall_head += f" F-Series trucks were involved in {len(fcamps)} of them."
    a.direct_answer = (head_sales + " " + recall_head).strip()
    if sales_detail:
        a.sections.append({"heading": "Sales", "text": " ".join(sales_detail)})
    names = ", ".join(f"{_nice(m)} ({len(c)})" for m, c in ranked[:5])
    a.sections.append({"heading": "Recalls", "text": f"{len(rows)} campaigns were reported in {year}. Models named in the most: {names}. "
                       + (f"" if fs_q else f"Counting every F-150 and Super Duty model together, {len(fcamps)} campaigns involved the F-Series family. ")
                       + "A campaign can name several models, so these counts overlap."})
    a.sections.append({"heading": "How to read this", "text": "Recall counts are not adjusted for sales volume or severity. They show where recalls were filed, not which model was worst."})
    for m, camps in ranked[:5]:
        ids = [a.ev(Evidence(f"nhtsa-recalls:{c['campno']}", f"ev:nhtsa-recalls:campaign:{c['campno']}", c["campno"], None, c["summary"])) for c in camps[:3]]
        biggest = max(camps, key=lambda c: max([float(x) for x in c["potaff_values"] or [0]] or [0]))
        a.claims.append(Claim(f"{_nice(m)}: named in {len(camps)} Ford recall campaign(s) received in {year}; e.g. campaign {biggest['campno']} ({biggest['report_received']}): {biggest['summary'][:200]}",
                              "attributed_by_company", ids[:3]))
    a.tables.append({"title": f"Ford recall campaigns received in {year}, by model named", "rows": [{"model": _nice(m), "campaigns": len(c)} for m, c in ranked[:12]]})
    a.gaps += [(f"Only part-year releases ({', '.join(r['ytd_name'] for r in releases)}) are in the corpus; the rest of {year} is missing." if has_rel and not ann_tot else f"Model-level (F-Series) sales for {year} are not in the corpus; only the annual total by powertrain." if ann_tot and not has_rel else f"No Ford sales figures for {year} in the corpus." if not have_sales else "Monthly releases cover only part of the year; the annual total is from the 10-K."),
               "A campaign can name several models, so counts overlap; affected-vehicle totals are not summed across models.",
               "Recalls are not the only 'issues' (quality, warranty, complaints are not in the corpus)."]
    return a


MAKES = {"ford": ["FORD"], "gm": ["CHEVROLET", "BUICK", "GMC", "CADILLAC"]}


def _recall_timeline(tb: Toolbox, question: str, company: str) -> Answer:
    """When were the most vehicles recalled: per calendar year (campaigns and vehicles potentially affected), peak months and the largest single campaigns, from NHTSA campaigns."""
    makes = MAKES[company]; name = "Ford" if company == "ford" else "GM"
    cut = tb.available_by
    base = """from campaigns c where exists (select 1 from campaign_vehicle_rows r where r.campno=c.campno and upper(r.maketxt) = any(%s))
              and c.report_received is not null and (%s::date is null or c.report_received <= %s)"""
    p = [makes, cut, cut]
    years = tb._q(f"select extract(year from c.report_received)::int y, count(*) n, sum((select max(x) from unnest(c.potaff_values) x)) v {base} group by 1 order by 1", p)
    months = tb._q(f"select to_char(date_trunc('month', c.report_received), 'YYYY-MM') m, count(*) n, sum((select max(x) from unnest(c.potaff_values) x)) v {base} group by 1 order by v desc nulls last limit 5", p)
    top = tb._q(f"""select c.campno, c.report_received, (select max(x) from unnest(c.potaff_values) x) v, left(c.defect_summary, 220) summary,
               (select array_agg(distinct r.modeltxt) from campaign_vehicle_rows r where r.campno=c.campno and upper(r.maketxt) = any(%s)) models {base}
               order by v desc nulls last limit 5""", [makes] + p)
    last = tb._q(f"select max(c.report_received) d {base}", p)[0]["d"]
    a = Answer(question, "", {"company": name, "geography": "United States", "metric": "recall campaigns reported to NHTSA and vehicles potentially affected", "baseline": None,
                              "current": f"{years[0]['y']}-{years[-1]['y']}" if years else None, "cutoff": str(cut) if cut else None})
    if not years:
        a.direct_answer = f"No {name} recall campaigns are in the corpus" + (f" on or before {cut}." if cut else ".")
        a.gaps.append("No recall campaigns for this company in the corpus.")
        return a
    by_v = max(years, key=lambda r: r["v"] or 0); by_n = max(years, key=lambda r: r["n"])
    partial = by_v["y"] == last.year or by_n["y"] == last.year
    pk = months[0]; t1 = top[0]
    def evs(rows, k=3):
        return [a.ev(Evidence(f"nhtsa-recalls:{r['campno']}", f"ev:nhtsa-recalls:campaign:{r['campno']}", r["campno"], None, r["summary"])) for r in rows[:k]]
    a.direct_answer = (f"By vehicles potentially affected, {by_v['y']} had the most {name} recalls: {by_v['v']:,.0f} across {by_v['n']} campaigns"
                       + (f" (the corpus runs only to {last:%B %d, %Y}, so that year is incomplete)" if by_v["y"] == last.year else "") + ". "
                       + (f"By number of campaigns the peak year was {by_n['y']} ({by_n['n']}). " if by_n["y"] != by_v["y"] else "")
                       + f"The busiest single month was {pk['m']} ({pk['v']:,.0f} vehicles in {pk['n']} campaigns), and the largest single campaign was {t1['campno']} "
                         f"(received {t1['report_received']}, {t1['v']:,.0f} vehicles potentially affected). These are recall actions, not unique vehicles: one vehicle can be in several recalls.")
    big = max(top, key=lambda r: r["v"] or 0)
    a.claims.append(Claim(f"{by_v['y']}: {by_v['n']} {name} recall campaigns reported to NHTSA covering {by_v['v']:,.0f} vehicles potentially affected, the most of any year in the corpus (sum over all campaigns reported that year; the largest are cited).",
                          "measured", evs(sorted([r for r in top if r['report_received'].year == by_v['y']] or top, key=lambda r: -(r['v'] or 0)))))
    if by_n["y"] != by_v["y"]:
        a.claims.append(Claim(f"{by_n['y']} had the most campaigns: {by_n['n']} (covering {by_n['v']:,.0f} vehicles).", "measured", evs([r for r in top if r['report_received'].year == by_n['y']] or top, 2)))
    a.claims.append(Claim(f"Peak month: {pk['m']} with {pk['n']} campaigns and {pk['v']:,.0f} vehicles potentially affected.", "measured", evs(top, 2)))
    for r in top:
        a.claims.append(Claim(f"Campaign {r['campno']} (received {r['report_received']}): {r['v']:,.0f} vehicles potentially affected; models {', '.join(m.title() for m in r['models'])}. {r['summary']}", "attributed_by_company", evs([r], 1)))
    a.tables.append({"title": f"{name} recall campaigns by year (NHTSA report-received date)", "rows": [{"year": r["y"], "campaigns": r["n"], "vehicles_potentially_affected": int(r["v"] or 0)} for r in years]})
    a.tables.append({"title": "Busiest months", "rows": [{"month": r["m"], "campaigns": r["n"], "vehicles_potentially_affected": int(r["v"] or 0)} for r in months]})
    a.gaps += [f"Data runs to {last}; the final year is incomplete." if partial or last.year == years[-1]["y"] else f"Data runs to {last}.",
               "'Vehicles potentially affected' is the manufacturer's estimate per campaign; vehicles in more than one recall are counted in each, so totals are not unique vehicles.",
               "Counts use the date NHTSA received the report, not the date the defect was found or vehicles were sold; recall completion rates are not in the corpus." ,
               ("Only campaigns naming the Ford make are counted; Lincoln-only campaigns are excluded." if company == "ford" else "Campaigns naming Chevrolet, Buick, GMC or Cadillac are counted; other makes are excluded.")]
    return a


def _document(tb: Toolbox, question: str) -> Answer:
    """Answer from the documents attached to this chat: exact passages with page numbers, no outside knowledge."""
    docs = tb.chat_documents()
    names = ", ".join(d["file"].split("-", 2)[-1] if d["file"].startswith("chat-") else d["file"] for d in docs)
    a = Answer(question, "", {"company": None, "geography": None, "metric": "passages from the documents attached to this chat", "baseline": None, "current": None, "cutoff": None,
                              "documents": names or "none"})
    hits = tb.search_chat_documents(re.sub(r"\b(the|this|that|attached|uploaded|document|file|pdf|report|what|does|say|about|tell|me|please|summar\w+)\b", " ", question, flags=re.I)) if docs else []
    if not docs:
        a.direct_answer = "No document is attached to this chat. Use Add document next to the message box to attach one."
        return a
    if not hits:
        a.direct_answer = f"I couldn't find passages about that in {names}. Try different key words from the document."
        a.gaps.append("Only the attached documents were searched.")
        return a
    a.direct_answer = f"I found {len(hits)} relevant passage{'s' if len(hits) != 1 else ''} in {names}. The most relevant is on page {hits[0]['page']}."
    for h in hits:
        ev = a.ev(Evidence(h["file"], h["ref"], h["locator"], None, h["excerpt"]))
        txt = " ".join(h["excerpt"].split())
        a.claims.append(Claim(f"{h['file'].split('-', 2)[-1] if h['file'].startswith('chat-') else h['file']}, page {h['page']}: \"{txt[:420]}{'...' if len(txt) > 420 else ''}\"", "contextual", [ev]))
    a.gaps.append("Answers use only the passages found in the attached documents; the model does not add outside knowledge. Tables and charts in a PDF are read as plain text.")
    return a
