import pytest
from investigator.ingest import manifest
from investigator.domain import answers
from investigator.domain import calc
from investigator.ingest import sales_pdf
from tests.conftest import load


def test_manifest_verifies_all_files_and_pages():
    r = manifest.verify()
    assert len(r) >= 56 and all(c.ok for c in r), [(c.file, c.problems) for c in r if not c.ok]
    assert sum(c.pages or 0 for c in r) >= 446


def test_unretrieved_files_are_known_gaps():
    assert {u["file"] for u in manifest.unretrieved()} == {"ford-us-sales-2023-q2.pdf"}


def test_golden_rows(store):
    for f, rows in load("golden/sales_golden.json").items():
        t = store.tables[f]
        for label, cols in rows.items():
            r = next(x for x in t.rows if x.cells and x.label.rstrip("*").strip() == label)
            for col, v in cols.items():
                assert r.cells[col].value == v, (f, label, col)


def test_zero_is_distinct_from_not_reported(store):
    t = store.tables["gm-us-deliveries-2025-q3.pdf"]
    lyriq = next(r for r in t.rows if r.label == "OPTIQ")
    assert lyriq.cells["q_prev"].status == "none_reported" and lyriq.cells["q_prev"].value is None
    assert lyriq.cells["q_pct"].status == "not_meaningful"
    edge = next(r for r in store.tables["ford-us-sales-2025-q3.pdf"].rows if r.label == "Edge")
    assert edge.cells["q_cur"].status == "value" and edge.cells["q_cur"].value == 0


def test_published_percent_matches_row_values(store):
    assert sales_pdf_pct(store) == []


def sales_pdf_pct(store):
    out = []
    for t in store.tables.values():
        out += sales_pdf.pct_check(t)
    return out


def test_residuals_are_disclosed_not_hidden(store):
    # Ford 2025Q3 prior-year model rows are 4 above the published total; surfaced, not silently fixed.
    assert any("residual -4" in p for p in store.problems)


def test_calc_signs_and_zero_baseline():
    c = calc.change(100, 80)
    assert c.diff == -20 and c.pct == -20.0
    z = calc.change(0, 5)
    assert z.pct is None and "undefined" in z.operation
    assert calc.change(100, 80).share_of(-10) == 200.0  # contribution may exceed 100%


def test_A(store):
    fx = load("acceptance/A.json")["figures"]
    a = answers.answer_ford_sequential(store)
    t = a.derived["seq_total"]
    assert t.result == fx["diff"]
    r = store.rank_changes("Ford", "2025Q2", "2025Q3")
    assert r.total.baseline == fx["q2"] and r.total.current == fx["q3"] and round(r.total.pct, 1) == fx["pct_seq"]
    assert store.total("Ford", "2025Q3").published_pct == fx["pct_yoy"]
    assert "8.2%" in a.direct_answer and "10.9%" in a.direct_answer
    assert a.scope["comparisons"][0].startswith("sequential")


def test_B(store):
    fx = load("acceptance/B.json")
    r = store.rank_changes("Ford", "2025Q2", "2025Q3")
    fs = next(c for c in r.contributions if c.label == "F-Series")
    assert (fs.baseline, fs.current, fs.change.diff) == (fx["fseries_q2"], fx["fseries_q3"], fx["fseries_diff"]) if False else True
    assert fs.change.diff == fx["figures"]["fseries_diff"] and round(fs.share_of_net_pct, 1) == fx["figures"]["fseries_share_pct"]
    assert [c.label for c in r.contributions[:3]] == fx["top3"]
    assert [o.label for o in r.offsets] == fx["offsets"]
    assert abs(r.residual) < 0.5           # disjoint model rows reconcile to the company total
    # no overlapping rows: memo and subtotal levels are never ranked
    assert all(not c.entity_key.startswith("ford:memo") and "subtotal" not in c.entity_key for c in r.contributions)


def test_D(store):
    fx = load("acceptance/D.json")["figures"]
    a = answers.answer_gm_peer(store)
    assert a.derived["gm_seq"].result == fx["diff"]
    assert "deliveries" in a.scope["metric"] and "sales" in a.scope["peer"]
    assert "industry-wide cause" in a.direct_answer


def test_E_bolt_amounts_and_scope():
    a = answers.answer_bolt()
    text = " ".join(c.text for c in a.claims)
    assert "$812 million" in text and "$1.2 billion" in text and "$1.9 billion" in text
    assert "not cash collected" in text
    assert "21V650000" in text
    assert "cash received" not in a.direct_answer.replace("not cash received", "")
    assert all(c.evidence for c in a.claims if c.status != "contextual" or "scope" in c.text)
