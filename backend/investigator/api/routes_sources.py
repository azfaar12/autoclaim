"""Source documents, pages, passages and extracted tables, resolved by source id (never by client-supplied path)."""
from __future__ import annotations
import io, json, uuid
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from psycopg.rows import dict_row

from investigator.api.deps import current_user
from investigator.core import config
from investigator.db import connection as db

router = APIRouter(prefix="/v1")


def _source(source_id: str, user: dict) -> dict:
    try:
        uuid.UUID(source_id)
    except ValueError:
        raise HTTPException(404, "unknown source")
    with db.connect() as c, c.cursor(row_factory=dict_row) as cur:
        cur.execute("select s.id, s.file, s.url, s.doc_type, s.publication_date, s.publication_provenance, s.scope_conversation_id, sv.pages from sources s join source_versions sv on sv.source_id=s.id and sv.is_current where s.id=%s", (source_id,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "unknown source")
    if r["scope_conversation_id"]:                         # chat-private document: only the chat's owner may open it (404, not 403, so existence is not revealed)
        with db.connect() as c:
            if not c.execute("select 1 from conversations where id=%s and owner_id=%s", (r["scope_conversation_id"], user["sub"])).fetchone():
                raise HTTPException(404, "unknown source")
    return r


def _path(file: str) -> Path:
    p = (config.corpus_dir() / file).resolve()
    if config.corpus_dir().resolve() not in p.parents:      # defence in depth: file names come from the manifest, never the client
        raise HTTPException(404)
    return p


@router.get("/sources/{source_id}/file")
def source_file(source_id: str, user: dict = Depends(current_user)):
    r = _source(source_id, user)
    p = _path(r["file"])
    if p.suffix == ".pdf":
        return FileResponse(p, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{p.name}"', "X-Content-Type-Options": "nosniff"})
    if p.suffix in (".html", ".htm"):   # SEC HTML: served inert (sandboxed, no scripts)
        return FileResponse(p, media_type="text/html; charset=utf-8", headers={"Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:", "X-Content-Type-Options": "nosniff"})
    return FileResponse(p, media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{p.name}"'})


@router.get("/sources/{source_id}/page/{page}.png")
def source_page(source_id: str, page: int, bbox: str | None = Query(default=None, description="x0,top,x1,bottom in PDF points"), user: dict = Depends(current_user)):
    import pdfplumber
    r = _source(source_id, user)
    p = _path(r["file"])
    if p.suffix != ".pdf":
        raise HTTPException(400, "not a PDF")
    with pdfplumber.open(p) as pdf:
        if page < 1 or page > len(pdf.pages):
            raise HTTPException(404, "page out of range")
        im = pdf.pages[page - 1].to_image(resolution=110)
        if bbox:
            try:
                x0, t, x1, b = [float(v) for v in bbox.split(",")]
                im.draw_rect((x0 - 2, t - 2, x1 + 2, b + 2), fill=(255, 220, 0, 90), stroke=(255, 140, 0), stroke_width=2)
            except ValueError:
                raise HTTPException(400, "bad bbox")
        buf = io.BytesIO(); im.save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.get("/sources/{source_id}/passage")
def source_passage(source_id: str, locator: str = Query(max_length=60), context: int = Query(default=1, ge=0, le=3), user: dict = Depends(current_user)):
    r = _source(source_id, user)
    with db.connect() as c, c.cursor(row_factory=dict_row) as cur:
        cur.execute("select p.locator, p.section, p.page, p.kind, p.text from passages p join source_versions sv on sv.id=p.source_version_id and sv.is_current where sv.source_id=%s and p.locator=%s", (source_id, locator))
        row = cur.fetchone()
        ctx = []
        if row and locator.startswith("b") and locator[1:].isdigit():
            n = int(locator[1:])
            cur.execute("select p.locator, p.text from passages p join source_versions sv on sv.id=p.source_version_id and sv.is_current where sv.source_id=%s and p.locator = any(%s) order by p.id",
                        (source_id, [f"b{i}" for i in range(max(0, n - context), n + context + 1)]))
            ctx = cur.fetchall()
    if not row:
        raise HTTPException(404, "passage not found")
    return {"source": {"id": str(r["id"]), "file": r["file"], "doc_type": r["doc_type"], "publisher_url": r["url"], "publication_date": str(r["publication_date"]) if r["publication_date"] else None},
            "passage": row, "context": ctx}


@router.get("/sources/{source_id}/table")
def source_table(source_id: str, user: dict = Depends(current_user)):
    """Extracted sales table rows for side-by-side comparison with the original page."""
    r = _source(source_id, user)
    with db.connect() as c, c.cursor(row_factory=dict_row) as cur:
        cur.execute("""select t.id, t.layout_id, t.page, t.title, t.review_status, t.reconciliation from source_tables t join source_versions sv on sv.id=t.source_version_id and sv.is_current where sv.source_id=%s order by t.page""", (source_id,))
        tables = cur.fetchall()
        if not tables:
            raise HTTPException(404, "no extracted table for this source")
        for t in tables:
            cur.execute("select row_idx, row_label, col_name, raw, value, status, level, bbox from source_cells where table_id=%s order by row_idx, col_name", (t["id"],))
            t["cells"] = cur.fetchall()
    return JSONResponse(json.loads(json.dumps({"source_id": source_id, "tables": tables}, default=str)))


