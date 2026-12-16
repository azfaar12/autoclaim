"""Liveness and readiness."""
from __future__ import annotations
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from investigator.core import config
from investigator.db import connection as db

router = APIRouter()


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/ready")
def ready():
    checks = {"database": False, "corpus_imported": False, "model_configured": bool(config.groq_key()), "corpus_dir": config.corpus_dir().exists()}
    try:
        with db.connect(connect_timeout=5) as c:
            checks["database"] = True
            checks["corpus_imported"] = c.execute("select count(*) from source_versions where is_current").fetchone()[0] > 0
    except Exception as e:
        checks["database_error"] = type(e).__name__
    ok = checks["database"] and checks["corpus_imported"] and checks["corpus_dir"]
    return JSONResponse({"ready": ok, **checks, "mode": "llm" if checks["model_configured"] else "deterministic"}, status_code=200 if ok else 503)
