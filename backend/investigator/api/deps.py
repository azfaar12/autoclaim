"""Shared dependencies: authenticated user and the investigation service."""
from __future__ import annotations
from fastapi import Header, HTTPException

from investigator.core import auth
from investigator.db import connection as db
from investigator.services.investigation_service import InvestigationService

service = InvestigationService(lambda: db.connect())


def current_user(authorization: str | None = Header(default=None)) -> dict:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "missing bearer token")
    try:
        return auth.verify_token(authorization.split(" ", 1)[1])
    except auth.AuthError:
        raise HTTPException(401, "invalid token")


