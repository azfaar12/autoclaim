"""FastAPI application factory: routers, security headers, request ids, redacted errors."""
from __future__ import annotations
import logging, uuid
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from investigator.api import health, routes_corpus, routes_investigations, routes_sources

log = logging.getLogger("investigator")


def create_app() -> FastAPI:
    app = FastAPI(title="Ford/GM Investigator backend", docs_url=None, redoc_url=None, openapi_url=None)   # no public API explorer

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
