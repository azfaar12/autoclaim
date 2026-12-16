"""Import pipeline: verify -> parse by type -> stage -> validate -> atomic commit per source version.

A failed file rolls back its own transaction and is recorded in the run; the last committed version stays current.
Reprocessing is keyed by (content hash, parser version): the same key is skipped.
"""
from __future__ import annotations
import json, re, time, zipfile
from datetime import date
from pathlib import Path
from psycopg.types.json import Jsonb

from investigator.ingest import catalog as cat
from investigator.ingest import manifest as mf
from investigator.ingest import narrative
from investigator.ingest import recalls
from investigator.ingest import annual, sales_pdf
from investigator.core.config import corpus_dir
from investigator.db.connection import connect
from investigator.domain.evidence import PARSER_VERSIONS, source_version
from investigator.tools.sales_store import SalesStore, slug

FACT_CONCEPTS = re.compile(r"(Revenue|NetIncomeLoss|OperatingIncomeLoss|Warranty|LossContingency|GrossProfit|CostOfRevenue|IncomeLoss)")
MAKE_COMPANY = {"FORD": "ford", "LINCOLN": "ford", "CHEVROLET": "gm", "BUICK": "gm", "GMC": "gm", "CADILLAC": "gm"}
GOLDEN_VERIFIED = {  # layouts whose tables were checked against the original page (golden fixtures + page review)
    "ford-us-sales-2025-q2.pdf", "ford-us-sales-2025-q3.pdf", "gm-us-deliveries-2025-q2.pdf", "gm-us-deliveries-2025-q3.pdf", "ford-us-sales-2024-q3.pdf",
    # added with the multi-year window: same layout, totals cross-checked against neighbouring releases and the rendered page
    "ford-us-sales-2024-q4.pdf", "ford-us-sales-2025-q1.pdf", "ford-us-sales-2025-q4.pdf", "ford-us-sales-2026-q1.pdf",
}


def clean(s: str) -> str:
    return s.replace("\x00", "")


def _upsert_source(cur, m: dict) -> str:
    cur.execute("""insert into sources (file, company, source_type, doc_type, url, accession, reporting_period, publication_date, publication_provenance, scope_conversation_id)
      values (%(file)s,%(company)s,%(source_type)s,%(doc_type)s,%(url)s,%(accession)s,%(reporting_period)s,%(publication_date)s,%(publication_provenance)s,%(scope_conversation_id)s)
      on conflict (file) do update set company=excluded.company, source_type=excluded.source_type, doc_type=excluded.doc_type, url=excluded.url,
        accession=excluded.accession, reporting_period=excluded.reporting_period, publication_date=excluded.publication_date,
        publication_provenance=excluded.publication_provenance, scope_conversation_id=excluded.scope_conversation_id returning id""", m)
    return cur.fetchone()[0]


def _copy_passages(cur, sv_id, passages) -> int:
    n = 0
    with cur.copy("copy passages (source_version_id, locator, section, page, kind, text, meta) from stdin") as cp:
        for p in passages:
            cp.write_row((sv_id, p.locator, clean(p.section) if p.section else None, p.page, p.kind, clean(p.text), "{}")); n += 1
    return n


# ---------------- per-type importers (each returns counts, review flags) ----------------
def imp_sales_pdf(cur, sv_id, ref, m, root):
    t = (sales_pdf.extract_ford if m["company"] == "ford" else sales_pdf.extract_gm)(m["file"], root)
    pct_bad = sales_pdf.pct_check(t)
    if pct_bad:
        raise ValueError("percent consistency failed: " + "; ".join(pct_bad[:3]))
    status = "verified" if m["file"] in GOLDEN_VERIFIED else "needs_review"
    cur.execute("insert into source_tables (source_version_id, layout_id, page, title, review_status, reconciliation) values (%s,%s,%s,%s,%s,%s) returning id",
                (sv_id, t.layout_id, next(r.page for r in t.rows if r.cells), f"{t.company} U.S. {t.basis.replace('us_', '')} {t.quarter}", status, Jsonb(t.problems)))
    table_id = cur.fetchone()[0]
    cells = 0
    with cur.copy("copy source_cells (table_id,row_idx,row_label,col_name,raw,value,status,unit,level,parent,brand,bbox) from stdin") as cp:
        for r in t.rows:
            if not r.cells or r.level in ("other", "unclassified"):
                continue
            for c in r.cells.values():
                unit = "percent" if c.column.endswith("pct") else "vehicles"
                cp.write_row((table_id, r.index, r.label, c.column, c.raw, c.value, c.status, unit, r.level, r.parent, r.brand, json.dumps(list(c.bbox)))); cells += 1
    store = SalesStore.__new__(SalesStore); store.obs = []; store.tables = {}; store.problems = []
    store._load(t)
    with cur.copy("copy sales_observations (company_id,geography,period,period_type,basis,level,entity_key,label,brand,value,status,source_column,published_pct,source_version_id,evidence_id) from stdin") as cp:
        for o in store.obs:
            cp.write_row((m["company"], o.geography, o.period, o.period_type, o.basis, o.level, o.entity_key, o.label, o.brand, o.value, o.status,
                          o.source_column, o.published_pct, sv_id, o.evidence.id))
    # model families
    fams = {(o.entity_key, o.label, o.level) for o in store.obs if o.level in ("model", "variant")}
    if fams:
        cur.executemany("insert into model_families (id, company_id, label, level) values (%s,%s,%s,%s) on conflict (id) do nothing",
                        [(k, m["company"], lb, lv) for k, lb, lv in fams])
    return {"table_rows": len([r for r in t.rows if r.cells]), "cells": cells, "observations": len(store.obs), "residuals": len(t.problems)}, \
           ([f"{len(t.problems)} disclosed residual(s)"] if t.problems else []) + ([] if status == "verified" else ["table layout awaiting visual review"])


def imp_html(cur, sv_id, ref, m, root):
    ps = narrative.html_blocks(m["file"], root)
    return {"passages": _copy_passages(cur, sv_id, ps)}, ([] if ps else ["no text extracted"])


def imp_pdf_text(cur, sv_id, ref, m, root):
    ps = narrative.pdf_pages(m["file"], root)
    low = [p.locator for p in ps if len(p.text.strip()) < 30]
    counts = {"passages": _copy_passages(cur, sv_id, ps), "pages": len(ps), "low_text_pages": len(low)}
    flags = [f"{len(low)} page(s) with unusable text layer (needs OCR/review): {low[:5]}"] if low else []
    if m.get("company") in ("ford", "gm"):
        rows, problems = annual.extract(ps)
        if problems:
            flags += [f"annual U.S. sales table not stored: {x}" for x in problems]        # an unreconciled table is never stored as figures
        elif rows:
            for r in rows:
                cur.execute("insert into annual_sales (source_version_id, company_id, year, basis, powertrain, value, locator, line) values (%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing",
                            (sv_id, m["company"], r.year, r.basis, r.powertrain, r.value, r.locator, r.line))
            counts["annual_sales_rows"] = len(rows)
    return counts, flags


def _population(text: str) -> int | None:
    mm = re.search(r"U\.S\.\s+Population Of Affected Vehicles\s*([\d,]+)", text, re.I) or re.search(r"U\.S\. population of affected vehicles:\s*([\d,]+)", text, re.I)
    return int(mm.group(1).replace(",", "")) if mm else None


def imp_notice(cur, sv_id, ref, m, root):
    ps = narrative.pdf_pages(m["file"], root)
    for p in ps:
        p.kind = "notice_page"
    n = _copy_passages(cur, sv_id, ps)
    full = "\n".join(p.text for p in ps)
    f = m["file"]
    if "25B45" in f:
        program, ntype, camp = "25B45", "customer_satisfaction_program", None
    else:
        program = re.search(r"Safety Recall (\w+)", full).group(1)
        ntype = "safety_recall_supplement" if re.search(r"Supplement #\d", full) else "safety_recall"
        camp = "25V163000"
    hold = re.search(r"NEW VEHICLE (RECOMMENDED )?DEMONSTRATION / DELIVERY HOLD", full)
    scope = re.search(r"((?:Certain )?20\d\d[-\d]* Model Year [^\n]+)", full)
    pop = _population(full)
    # supersession: a supplement supersedes the earlier notice of the same program
    sup = None
    if ntype == "safety_recall_supplement":
        cur.execute("select dn.id from dealer_notices dn join source_versions sv on sv.id=dn.source_version_id where dn.program_id=%s and dn.notice_type='safety_recall' order by dn.published desc limit 1", (program,))
        row = cur.fetchone(); sup = row[0] if row else None
    cur.execute("""insert into dealer_notices (source_version_id, program_id, nhtsa_campno, notice_type, new_vehicle_hold, hold_wording, published, supersedes_id, population, population_scope, scope_models)
        values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (sv_id, program, None, ntype, bool(hold), hold.group(0) if hold else None, m["publication_date"], sup, pop,
                 "U.S. population stated in the notice" if pop else None, scope.group(1) if scope else None))
    return {"passages": n, "population": pop, "type": ntype}, []


def imp_recalls(cur, sv_id, ref, m, root):
    st = recalls.Stats()
    cur.execute("delete from campaigns")  # cascades vehicle rows and links; reloaded atomically below
    camps: dict[str, dict] = {}
    rows = 0
    with cur.copy("copy campaign_vehicle_rows (record_id,campno,maketxt,modeltxt,yeartxt,compname,bgman,endman,potaff,mfgcampno,source_version_id) from stdin") as cp:
        buf = []
        for r in recalls.stream_rows(stats=st):
            rows += 1
            c = camps.setdefault(r["CAMPNO"], dict(makes=set(), mfgtxt=r["MFGTXT"], rcltype=r["RCLTYPECD"], rc=parse(r["RCDATE"]), od=parse(r["ODATE"]),
                                                    da=parse(r["DATEA"]), potaff=set(), n=0, d=r["DESC_DEFECT"], q=r["CONEQUENCE_DEFECT"], a=r["CORRECTIVE_ACTION"]))
            c["makes"].add(r["MAKETXT"]); c["n"] += 1
            if r["POTAFF"].strip():
                c["potaff"].add(float(r["POTAFF"]))
            buf.append((int(r["RECORD_ID"]), r["CAMPNO"], r["MAKETXT"], r["MODELTXT"], r["YEARTXT"], r["COMPNAME"], parse(r["BGMAN"]), parse(r["ENDMAN"]),
                        float(r["POTAFF"]) if r["POTAFF"].strip() else None, r["MFGCAMPNO"], sv_id))
    # campaigns must exist before rows (FK): insert campaigns first, then rows
    with cur.copy("copy campaigns (campno,make_texts,mfgtxt,rcltype,report_received,owner_notified,record_created,potaff_values,row_count,defect_summary,consequence_summary,corrective_action) from stdin") as cp:
        for k, c in camps.items():
            cp.write_row((k, "{" + ",".join('"' + x.replace('"', '') + '"' for x in sorted(c["makes"])) + "}", c["mfgtxt"], c["rcltype"], c["rc"], c["od"], c["da"],
                          "{" + ",".join(str(x) for x in sorted(c["potaff"])) + "}", c["n"], clean(c["d"]), clean(c["q"]), clean(c["a"])))
    with cur.copy("copy campaign_vehicle_rows (record_id,campno,maketxt,modeltxt,yeartxt,compname,bgman,endman,potaff,mfgcampno,source_version_id) from stdin") as cp:
        for row in buf:
            cp.write_row(row)
    return {"rows_total": st.rows_total, "rows_kept": st.rows_kept, "rows_rejected": st.rows_rejected, "campaigns": len(camps)}, \
           ([f"{st.rows_rejected} malformed rows rejected: {st.rejected_examples}"] if st.rows_rejected else [])


def parse(s):
    d = recalls.parse_date(s)
    return d


def imp_sec_json(cur, sv_id, ref, m, root):
    co = m["company"]; data = json.loads((root / m["file"]).read_text(encoding="utf-8"))
    if m["doc_type"] == "submissions":
        rec = data["filings"]["recent"]
        n = 0
        for i in range(len(rec["form"])):
            cur.execute("""insert into filings (accession, company_id, form, filing_date, report_date, primary_document, acceptance_datetime)
              values (%s,%s,%s,%s,%s,%s,%s) on conflict (accession) do update set form=excluded.form, filing_date=excluded.filing_date""",
                        (rec["accessionNumber"][i], co, rec["form"][i], rec["filingDate"][i], rec["reportDate"][i] or None, rec["primaryDocument"][i], rec["acceptanceDateTime"][i] or None))
            n += 1
        return {"filings": n, "additional_pages_not_downloaded": len(data["filings"].get("files", []))}, \
               ([f"{len(data['filings'].get('files', []))} older submissions page(s) not in corpus"] if data["filings"].get("files") else [])
    cur.execute("delete from financial_facts where company_id=%s", (co,))
    n = total = 0
    with cur.copy("copy financial_facts (company_id,taxonomy,concept,unit,scope,period_start,period_end,fy,fp,form,accession,filed,value,frame) from stdin") as cp:
        for tax, concepts in data["facts"].items():
            for concept, body in concepts.items():
                for unit, vals in body["units"].items():
                    for v in vals:
                        total += 1
                        if tax != "us-gaap" or not FACT_CONCEPTS.search(concept) or v.get("form") not in ("10-K", "10-Q"):
                            continue
                        cp.write_row((co, tax, concept, unit, "consolidated", v.get("start"), v["end"], v.get("fy"), v.get("fp"), v.get("form"), v.get("accn"), v["filed"], v["val"], v.get("frame")))
                        n += 1
    return {"facts_total": total, "facts_imported": n}, ["companyfacts carries no segment/dimension axes; segment scope must come from filing text"]


IMPORTERS = {"sales_pdf": ("sales_pdf", imp_sales_pdf), "html": ("html", imp_html), "pdf_text": ("pdf_text", imp_pdf_text), "notice": ("notice", imp_notice),
             "recalls": ("recalls", imp_recalls), "sec_json": ("sec_json", imp_sec_json)}


def seed_reference(cur):
    cur.execute("insert into companies (id,name,cik) values ('ford','Ford Motor Company','0000037996'),('gm','General Motors Company','0001467858') on conflict do nothing")
    for mk, co in MAKE_COMPANY.items():
        cur.execute("insert into makes (make, company_id) values (%s,%s) on conflict do nothing", (mk, co))


ALIASES = [("ford:model:f-series", ["F-150", "F-150 Lightning", "F-150 Hybrid", "Super Duty", "F-250", "F-350"], "subset of the F-Series sales family"),
           ("gm:model:total-silverado", ["Silverado", "Silverado 1500", "Silverado HD"], "sales family row 'TOTAL Silverado'"),
           ("gm:model:total-sierra", ["Sierra", "Sierra 1500", "Sierra HD"], "sales family row 'TOTAL Sierra'")]


def seed_aliases(cur):
    for fam, names, note in ALIASES:
        cur.execute("select 1 from model_families where id=%s", (fam,))
        if cur.fetchone():
            for a in names:
                cur.execute("insert into model_aliases (alias,family_id,scope_note) values (%s,%s,%s) on conflict do nothing", (a, fam, note))


def link_notices(cur) -> int:
    """Notices <-> campaigns, recording the basis of each link."""
    cur.execute("delete from notice_campaign_links")
    cur.execute("update dealer_notices set nhtsa_campno=null")
    cur.execute("""insert into notice_campaign_links (notice_id, campno, basis)
        select distinct dn.id, c.campno, 'manufacturer campaign number ' || dn.program_id || ' matches MFGCAMPNO in NHTSA rows'
        from dealer_notices dn join campaign_vehicle_rows r on r.mfgcampno = dn.program_id
        join campaigns c on c.campno = r.campno where dn.notice_type <> 'customer_satisfaction_program'""")
    cur.execute("update dealer_notices dn set nhtsa_campno = l.campno from notice_campaign_links l where l.notice_id = dn.id")
    return cur.rowcount


def rebuild_gaps(cur, run_id, root, catalog_):
    cur.execute("delete from coverage_gaps")
    for u in mf.unretrieved(root):
        cur.execute("insert into coverage_gaps (company,period,metric,source_type,reason,origin,detail,run_id) values (%s,%s,%s,%s,%s,%s,%s,%s)",
                    ("ford", re.search(r"(20\d\d)-q(\d)", u["file"]).expand(r"\1Q\2"), "us_sales", "sales_release",
                     f"{u['file']} could not be downloaded ({u['error'][:60]}); only the HTML exhibit narrative is in the corpus", "manifest_unretrieved", Jsonb(u), run_id))
    have = {m["accession"] for m in catalog_.values() if m["accession"]}
    for co in ("ford", "gm"):
        cur.execute("select accession, form, report_date, filing_date from filings where company_id=%s and form in ('10-K','10-Q') and report_date between '2023-03-31' and '2025-12-31'", (co,))
        for acc, form, rd, fd in cur.fetchall():
            if acc not in have:
                cur.execute("insert into coverage_gaps (company,period,metric,source_type,reason,origin,detail,run_id) values (%s,%s,%s,%s,%s,%s,%s,%s)",
                            (co, str(rd), "filing", "sec_filing", f"{form} for period ending {rd} (filed {fd}, accession {acc}) is listed in submissions but not downloaded", "not_in_corpus", Jsonb({"accession": acc}), run_id))
    for co, basis in (("ford", "us_sales"), ("gm", "us_deliveries")):
        for y in (2023, 2024, 2025):
            for q in range(1, 5):
                p = f"{y}Q{q}"
                if p > "2025Q3":
                    continue
                cur.execute("""select 1 from sales_observations o join source_versions sv on sv.id=o.source_version_id and sv.is_current
                               where o.company_id=%s and o.period=%s and o.period_type='quarter' and o.level='company_total' limit 1""", (co, p))
                if not cur.fetchone():
                    cur.execute("insert into coverage_gaps (company,period,metric,source_type,reason,origin,detail,run_id) values (%s,%s,%s,%s,%s,%s,%s,%s)",
                                (co, p, basis, "sales_release", f"no {co.upper()} U.S. quarterly total for {p} in imported sales tables (no release or comparative column)", "not_in_corpus", Jsonb({}), run_id))
    cur.execute("select accession, filing_date from filings where company_id='gm' and form='10-K' and report_date='2021-12-31'")
    for acc, fd in cur.fetchall():
        cur.execute("insert into coverage_gaps (company,period,metric,source_type,reason,origin,detail,run_id) values (%s,%s,%s,%s,%s,%s,%s,%s)",
                    ("gm", "2021", "filing", "sec_filing", f"GM FY2021 10-K (accession {acc}, filed {fd}) is not in the corpus; Bolt 2021 accounting is cited from the FY2022 10-K retrospective disclosure",
                     "not_in_corpus", Jsonb({"accession": acc}), run_id))
    cur.execute("insert into coverage_gaps (company,period,metric,source_type,reason,origin,run_id) values (%s,%s,%s,%s,%s,%s,%s)",
                ("ford", None, "dealer_inventory", "dealer_notice", "Dealer inventory, purchases lost and per-campaign costs are not in the downloaded corpus", "not_in_corpus", run_id))


def run_import(only: list[str] | None = None, force: bool = False) -> dict:
    root = corpus_dir()
    t0 = time.time()
    checks = {c.file: c for c in mf.verify(root, only=only)}
    catalog_ = cat.build(root, only=only)
    manifest_ = {e["file"]: e for e in mf.load_manifest(root)["files"]}
    scoped = {m["scope_conversation_id"] for m in catalog_.values() if m.get("scope_conversation_id")}
    if scoped:                                            # chat-private documents whose chat was deleted are not re-imported (the chat's delete cascaded their rows)
        with connect() as _c:
            alive = {str(r[0]) for r in _c.execute("select id from conversations where id = any(%s)", (list(scoped),)).fetchall()}
        catalog_ = {f: m for f, m in catalog_.items() if not m.get("scope_conversation_id") or str(m["scope_conversation_id"]) in alive}
    summary = {"files": {}, "failures": [], "committed": 0, "unchanged": 0}
    with connect(autocommit=False) as conn:
        cur = conn.cursor()
        cur.execute("insert into ingestion_runs (command, parser_versions) values ('import', %s) returning id", (Jsonb(PARSER_VERSIONS),))
        run_id = cur.fetchone()[0]; conn.commit()
        seed_reference(cur); conn.commit()
        order = ["sec_json", "sales_pdf", "recalls", "notice", "html", "pdf_text"]
        for kind in order:
            for f, m in catalog_.items():
                if m["kind"] != kind or (only and f not in only):
                    continue
                chk = checks[f]
                if not chk.ok:
                    summary["failures"].append({"file": f, "error": "hash/size/page verification failed: " + "; ".join(chk.problems)}); continue
                pkey, fn = IMPORTERS[kind]
                ref = source_version(f, chk.sha256, pkey)
                try:
                    with conn.transaction():
                        sid = _upsert_source(cur, m)
                        cur.execute("select id from source_versions where ref=%s and status='committed'", (ref,))
                        if cur.fetchone() and not force:
                            summary["files"][f] = "unchanged"; summary["unchanged"] += 1; continue
                        if force:
                            cur.execute("delete from source_versions where ref=%s", (ref,))
                        cur.execute("update source_versions set is_current=false where source_id=%s", (sid,))
                        cur.execute("""insert into source_versions (source_id, ref, content_hash, parser_version, bytes, pages, local_key, run_id)
                                       values (%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
                                    (sid, ref, chk.sha256, PARSER_VERSIONS[pkey], chk.bytes, chk.pages, f, run_id))
                        sv_id = cur.fetchone()[0]
                        counts, flags = fn(cur, sv_id, ref, m, root)
                        cur.execute("update source_versions set counts=%s, review_flags=%s where id=%s", (Jsonb(counts), Jsonb(flags), sv_id))
                    conn.commit()
                    summary["files"][f] = counts; summary["committed"] += 1
                except Exception as e:  # previous version stays current: this transaction rolled back
                    conn.rollback()
                    summary["failures"].append({"file": f, "error": f"{type(e).__name__}: {str(e)[:300]}"})
        for f, m in catalog_.items():
            if m["kind"] in ("text", "skip") and (not only or f in only):
                chk = checks[f]
                try:
                    with conn.transaction():
                        sid = _upsert_source(cur, m)
                        ref = source_version(f, chk.sha256)
                        cur.execute("select 1 from source_versions where ref=%s", (ref,))
                        if not cur.fetchone():
                            cur.execute("insert into source_versions (source_id, ref, content_hash, parser_version, bytes, local_key, run_id, counts) values (%s,%s,%s,'none',%s,%s,%s,%s)",
                                        (sid, ref, chk.sha256, chk.bytes, f, run_id, Jsonb({"note": "stored, not parsed"})))
                except Exception as e:
                    conn.rollback(); summary["failures"].append({"file": f, "error": str(e)[:200]})
        with conn.transaction():
            seed_aliases(cur)
            summary["notice_links"] = link_notices(cur)
            rebuild_gaps(cur, run_id, root, catalog_)
        status = "ok" if not summary["failures"] else ("partial" if summary["committed"] + summary["unchanged"] else "failed")
        summary["seconds"] = round(time.time() - t0, 1)
        cur.execute("update ingestion_runs set finished_at=now(), status=%s, counts=%s, failures=%s where id=%s",
                    (status, Jsonb({"committed": summary["committed"], "unchanged": summary["unchanged"]}), Jsonb(summary["failures"]), run_id))
        conn.commit()
        summary["status"] = status; summary["run_id"] = str(run_id)
    return summary
