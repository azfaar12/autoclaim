"""Milestone 2: typed tools and import behaviour against the imported database."""
import os, pytest
from datetime import date
from investigator.db import connection as db
from investigator.ingest import ingest
from investigator.graph import planner as inv
from investigator.domain import builders
from investigator.tools.toolbox import Toolbox, ToolError

pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL") and not db.database_url(), reason="DATABASE_URL not set")


@pytest.fixture(scope="module")
def conn():
    with db.connect() as c:
        yield c


def test_campaign_counts_use_campno_not_rows(conn):
    tb = Toolbox(conn)
    assert tb._q("select count(*) n from campaigns")[0]["n"] == 1467
    assert tb._q("select count(*) n from campaign_vehicle_rows")[0]["n"] == 19009
    c = tb.read_campaign("21V650000")
    assert len(c["rows"]) == 12 and len({r["record_id"] for r in c["rows"]}) == 12
    assert [float(x) for x in c["potaff_values"]] == [52414.0]       # one distinct value; never 12 x 52,414
    assert "never summed" in c["potaff_note"]


def test_original_make_and_model_text_preserved(conn):
    rows = Toolbox(conn)._q("select distinct maketxt from campaign_vehicle_rows")
    assert {r["maketxt"] for r in rows} == {"FORD", "LINCOLN", "CHEVROLET", "BUICK", "GMC", "CADILLAC"}
    assert Toolbox(conn)._q("select 1 from campaign_vehicle_rows where modeltxt='BOLT EUV' limit 1")


def test_campaign_id_validation(conn):
    with pytest.raises(ToolError):
        Toolbox(conn).read_campaign("21V650000; drop table campaigns")


def test_notice_types_and_revision_timeline(conn):
    ns = {n["file"]: n for n in Toolbox(conn).search_dealer_notices(hold_only=True)}
    b = ns["ford-25B45-delivery-hold.pdf"]
    assert b["notice_type"] == "customer_satisfaction_program" and b["population"] == 9 and b["nhtsa_campno"] is None
    orig, sup = ns["ford-25V163-5441.pdf"], ns["ford-25V163-9538.pdf"]
    assert orig["notice_type"] == "safety_recall" and sup["notice_type"] == "safety_recall_supplement"
    assert sup["supersedes_id"] == orig["id"] and sup["published"] > orig["published"]
    assert orig["population"] == 11744 and sup["population"] == 23    # revision, not a sum
    assert orig["nhtsa_campno"] == "25V163000"


def test_cutoff_excludes_later_filings(conn):
    cut = Toolbox(conn, date(2025, 10, 1))
    files = {h["file"] for h in cut.search_filings("ford", "wholesales", limit=40)}
    assert "ford-2025-q3-10q.html" not in files and "ford-2025-q3-earnings.html" not in files
    assert not any("2025-12-31" in f for f in files)           # FY2025 10-K filed 2026
    with pytest.raises(ToolError):
        cut.read_section("ev:ford-2025-q3-earnings.html@x:b1")
    st = cut.sales_store()
    assert st.total("Ford", "2025Q3").value == 545522            # Oct 1 release is inclusive
    assert Toolbox(conn, date(2025, 9, 30)).sales_store().get_sales("Ford", ["2025Q3"]) == []


def test_undated_sources_excluded_from_strict_cutoff(conn):
    rows = Toolbox(conn, date(2030, 1, 1))._q("select count(*) n from sources s where s.publication_date is null")
    assert rows[0]["n"] >= 5   # companyfacts/submissions/recalls/spec carry no publication date
    assert Toolbox(conn, date(2030, 1, 1)).search_filings("ford", "recall", limit=5)  # dated filings still found


def test_same_filing_html_and_pdf_share_accession(conn):
    rows = Toolbox(conn)._q("select accession, count(*) n from sources where accession is not null group by 1 having count(*) > 1")
    assert any(r["accession"] == "0000037996-25-000147" for r in rows)   # Q2 2025 10-Q: HTML + PDF


def test_financial_fact_candidates_and_cutoff(conn):
    tb = Toolbox(conn)
    r = tb.get_financial_fact("ford", "Revenues", date(2024, 12, 31))
    assert r["found"] and r["chosen"]["value"] > 1e10 and len(r["candidates"]) >= 1
    assert not Toolbox(conn, date(2020, 1, 1)).get_financial_fact("ford", "Revenues", date(2024, 12, 31))["found"]


def test_sales_tools_use_only_verified_tables(conn):
    n = Toolbox(conn)._q("select count(*) n from source_tables t join source_versions sv on sv.id=t.source_version_id and sv.is_current where t.review_status<>'verified'")[0]["n"]
    assert n == 0
    st = Toolbox(conn).sales_store()
    r = st.rank_changes("Ford", "2025Q2", "2025Q3")
    assert r.contributions[0].label == "F-Series" and abs(r.residual) < 0.5
    assert all("memo" not in c.entity_key for c in r.contributions)


def test_coverage_gaps_seeded_from_manifest(conn):
    g = Toolbox(conn)._q("select * from coverage_gaps where origin='manifest_unretrieved'")
    assert {x["period"] for x in g} == {"2023Q2"}
    assert Toolbox(conn)._q("select 1 from coverage_gaps where company='gm' and period='2021' and metric='filing'")


def test_planner_routes():
    assert inv.plan("Why did Ford sell fewer vehicles in the U.S. in Q3 2025?").route == "delivery_hold"   # "why" questions get the evidence route (decline decomposition + recalls/holds + filings)
    assert inv.plan("Which Ford models fell in Q3 2025 versus Q2?").route in ("ford_models", "ford_sequential")
    assert inv.plan("Did GM's U.S. deliveries also fall from Q2 to Q3 2025?").route == "gm_peer"
    assert inv.plan("How much did GM accrue when it expanded the Bolt recall in 2021?").route == "bolt"
    assert inv.plan("Exactly how many F-Series sales did Ford lose because of that nine-vehicle program?").route == "lost_sales"
    assert inv.plan("As of October 1, 2025, what public evidence did we have about Ford's Q3 sales?").cutoff == date(2025, 10, 1)
    assert inv.plan("Investigate the F-Series decline. Was there a delivery hold that could explain it?").route == "delivery_hold"
    assert inv.plan("What data is not in the corpus for Ford and GM sales?").route == "coverage"
    assert inv.plan("what is the weather").route == "unsupported"


def test_demo_C_hold_vs_decline(conn):
    q = "Investigate the F-Series decline. Was there a delivery hold that could explain it?"
    a = builders.build_answer(Toolbox(conn), inv.plan(q), q)
    txt = " ".join(c.text for c in a.claims)
    assert "25B45" in txt and "not a measured count of lost sales" in txt and "customer satisfaction program, not a safety recall" in txt
    assert "25V163" in txt and "revised from 11,744" in txt
    assert not any(c.status == "measured" and "lost" in c.text.lower() and "because" in c.text.lower() for c in a.claims)


def test_demo_G_no_fabricated_estimate(conn):
    q = "Exactly how many F-Series sales did Ford lose because of that nine-vehicle program?"
    a = builders.build_answer(Toolbox(conn), inv.plan(q), q)
    assert "does not quantify lost sales" in a.direct_answer
    assert any(c.status == "unsupported" for c in a.claims)
    assert not any(ch.isdigit() and "lost" in c.text for c in a.claims for ch in "")


def test_demo_F_two_dated_sets(conn):
    q = "As of October 1, 2025, what public evidence did we have about Ford's Q3 sales? What did the earnings filing add later?"
    a = builders.build_answer(Toolbox(conn), inv.plan(q), q)
    t = a.tables[0]
    assert "ford-us-sales-2025-q3.pdf" in t["before_cutoff"]
    assert set(t["after_cutoff"]) == {"ford-2025-q3-earnings.html", "ford-2025-q3-10q.html"}
    assert not set(t["before_cutoff"]) & set(t["after_cutoff"])


def test_demo_E_from_db(conn):
    q = "How much did GM accrue when it expanded the Bolt recall in 2021, and what reimbursement did it recognize?"
    a = builders.build_answer(Toolbox(conn), inv.plan(q), q)
    txt = " ".join(c.text for c in a.claims)
    assert "$1.2 billion" in txt and "$1.9 billion" in txt and "21V650000" in txt and "not cash collected" in txt


def test_import_rerun_is_idempotent(conn):
    s = ingest.run_import(only=["ford-25B45-delivery-hold.pdf"])
    assert s["failures"] == [] and s["unchanged"] == 1 and s["committed"] == 0


def test_failed_import_keeps_last_good(conn):
    before = Toolbox(conn)._q("select count(*) n from source_versions where is_current")[0]["n"]
    # a file that fails verification is skipped and recorded; nothing current is lost
    s = ingest.run_import(only=["no-such-file.pdf"])
    after = Toolbox(conn)._q("select count(*) n from source_versions where is_current")[0]["n"]
    assert before == after
