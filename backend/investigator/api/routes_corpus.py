"""Corpus coverage summary."""
from __future__ import annotations
import json
import logging
import uuid
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row

from investigator.api.deps import current_user
from investigator.db import connection as db

router = APIRouter(prefix="/v1")
log = logging.getLogger(__name__)


@router.get("/corpus/summary")
def corpus_summary(user: dict = Depends(current_user)):
    with db.connect() as c, c.cursor(row_factory=dict_row) as cur:
        def one(sql):
            cur.execute(sql); return cur.fetchone()
        out = {
            "files": one("select count(*) n from sources where scope_conversation_id is null")["n"],
            "pdf_pages": one("select coalesce(sum(sv.pages),0) n from source_versions sv join sources s on s.id=sv.source_id and s.scope_conversation_id is null where sv.is_current")["n"],
            "passages": one("select count(*) n from passages p join source_versions sv on sv.id=p.source_version_id and sv.is_current join sources s on s.id=sv.source_id and s.scope_conversation_id is null")["n"],
            "tables": one("select count(*) n from source_tables t join source_versions sv on sv.id=t.source_version_id and sv.is_current")["n"],
            "tables_verified": one("select count(*) n from source_tables t join source_versions sv on sv.id=t.source_version_id and sv.is_current where review_status='verified'")["n"],
            "sales_observations": one("select count(*) n from sales_observations o join source_versions sv on sv.id=o.source_version_id and sv.is_current")["n"],
            "campaigns": one("select count(*) n from campaigns")["n"], "campaign_rows": one("select count(*) n from campaign_vehicle_rows")["n"],
            "dealer_notices": one("select count(*) n from dealer_notices")["n"],
        }
        cur.execute("select company_id c, array_agg(distinct period order by period) p from sales_observations where level='company_total' and period_type='quarter' group by 1")
        out["sales_periods"] = {r["c"]: r["p"] for r in cur.fetchall()}
        cur.execute("select company, reporting_period p from sources where scope_conversation_id is null and source_type='sales_release' and reporting_period ~ '^20[0-9]{2}(Q[1-4]|-[0-9]{2})$' and company is not null")
        rel: dict[str, dict[str, str]] = {}                 # company -> quarter -> 'quarter' (whole-quarter release text) | 'month' (single-month release only)
        for r in cur.fetchall():
            p = r["p"]; q = p if "Q" in p else f"{p[:4]}Q{(int(p[5:]) - 1) // 3 + 1}"
            d = rel.setdefault(r["company"], {}); d[q] = "quarter" if "Q" in p else d.get(q, "month")
        out["release_periods"] = rel
        cur.execute("select id, status, started_at, finished_at, counts, failures from ingestion_runs order by started_at desc limit 1")
        out["last_run"] = cur.fetchone()
        cur.execute("select id, status, finished_at from ingestion_runs where status in ('ok','partial') order by finished_at desc limit 1")
        out["last_successful_import"] = cur.fetchone()
        cur.execute("select s.id, s.file, s.company, s.doc_type, s.source_type, s.reporting_period, s.publication_date, s.publication_provenance, s.accession, sv.pages, sv.counts, sv.review_flags from sources s join source_versions sv on sv.source_id=s.id and sv.is_current where s.scope_conversation_id is null order by s.file")
        out["sources"] = cur.fetchall()
        cur.execute("select source_type t, count(*) n from sources where scope_conversation_id is null group by 1 order by 2 desc")
        out["by_type"] = cur.fetchall()
        cur.execute("select min(report_received) a, max(report_received) b from campaigns")
        out["recall_range"] = cur.fetchone()
        cur.execute("select company_id c, array_agg(distinct year order by year) y from annual_sales group by 1")
        out["annual_years"] = {r["c"]: r["y"] for r in cur.fetchall()}
        cur.execute("select company, period, metric, origin, reason from coverage_gaps order by origin, company, period nulls last")
        out["gaps"] = cur.fetchall()
        cur.execute("select count(*) n from source_versions where is_current and jsonb_array_length(review_flags) > 0")
        out["extraction_flags"] = cur.fetchone()["n"]
    return JSONResponse(json.loads(json.dumps(out, default=str)))




from fastapi import File, Form, HTTPException, UploadFile  # noqa: E402
from investigator.ingest import upload as up  # noqa: E402


def _owns_conversation(user: dict, conversation_id: str) -> bool:
    import uuid
    try:
        uuid.UUID(conversation_id)
    except ValueError:
        return False
    with db.connect() as c:
        return c.execute("select 1 from conversations where id=%s and owner_id=%s", (conversation_id, user["sub"])).fetchone() is not None


@router.post("/corpus/documents")
def add_document(file: UploadFile = File(...), company: str = Form(...), doc_kind: str = Form(...),
                 reporting_period: str | None = Form(None), publication_date: str | None = Form(None),
                 conversation_id: str | None = Form(None), user: dict = Depends(current_user)):
    """Add a document. With conversation_id it is private to that chat; without, it joins the shared corpus.
    Sync endpoint on purpose: the import runs in a background thread and the UI polls the status."""
    import os
    if os.environ.get("INGEST_ENABLED", "1") == "0":
        raise HTTPException(403, "Adding documents is disabled on this server.")
    if conversation_id and not _owns_conversation(user, conversation_id):
        raise HTTPException(404, "conversation not found")
    data = file.file.read(up.MAX_BYTES + 1)
    try:
        return up.add_document(data, file.filename or "document", company, doc_kind, reporting_period or None, publication_date or None, conversation_id=conversation_id or None, uploader=user["sub"])
    except up.UploadError as e:
        raise HTTPException(422, str(e)) from None


@router.get("/corpus/documents/status")
def document_status(file: str, user: dict = Depends(current_user)):
    return up.job_status(file, user["sub"])


@router.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, user: dict = Depends(current_user)):
    """Delete one of the caller's chats together with every document uploaded into it (files, extracted text, cached findings)."""
    from investigator.ingest import purge
    try:
        uuid.UUID(conversation_id)
        return {"ok": True, **purge.purge_conversation(conversation_id, user["sub"])}
    except (ValueError, LookupError):
        raise HTTPException(404, "conversation not found") from None
    except purge.PurgeError:
        log.exception("could not delete the files of conversation %s", conversation_id[:8])
        raise HTTPException(500, "The chat's documents could not be deleted, so the chat was kept. Please try again.") from None


@router.get("/corpus/documents")
def chat_documents(conversation_id: str, user: dict = Depends(current_user)):
    """Documents attached to one of the caller's chats."""
    if not _owns_conversation(user, conversation_id):
        raise HTTPException(404, "conversation not found")
    with db.connect() as c, c.cursor(row_factory=dict_row) as cur:
        cur.execute("""select s.id, s.file, s.doc_type, s.publication_date, sv.pages, (select count(*) from passages p where p.source_version_id=sv.id) passages
                       from sources s left join source_versions sv on sv.source_id=s.id and sv.is_current where s.scope_conversation_id=%s order by s.file""", (conversation_id,))
        return {"documents": cur.fetchall()}
