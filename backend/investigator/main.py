"""FastAPI application factory: routers, security headers, request ids, redacted errors."""
from __future__ import annotations
import logging, os, uuid
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from investigator.api import health, routes_corpus, routes_investigations, routes_sources

log = logging.getLogger("investigator")


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    from investigator.core import logs
    logs.install()                                              # uvicorn may configure its handlers after the app object exists
    if os.environ.get("ORPHAN_SWEEP", "1") != "0":              # backup for chat deletion: removes files of chats that no longer exist
        from investigator.ingest import purge
        purge.start_sweeper()
    yield


def create_app() -> FastAPI:
    from investigator.core import logs
    logs.install()                                              # redact secrets in every log line, tracebacks included
    app = FastAPI(title="Ford/GM Investigator backend", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)   # no public API explorer

    @app.middleware("http")
    async def secure(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")[:64] or uuid.uuid4().hex[:16]
        try:
            resp = await call_next(request)
        except Exception:
            log.exception("unhandled error rid=%s path=%s", rid, request.url.path)     # details stay in server logs only
            resp = JSONResponse({"error": "internal", "request_id": rid}, status_code=500)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers["X-Request-Id"] = rid
        return resp

    for r in (health.router, routes_investigations.router, routes_sources.router, routes_corpus.router):
        app.include_router(r)
    return app


app = create_app()
