"""The knowledge graph for the explorer page: find a thing, see it, follow its links. Read-only, for signed-in users."""
from __future__ import annotations
from fastapi import APIRouter, Depends, HTTPException, Path, Query

from investigator.api.deps import current_user
from investigator.db import connection as db
from investigator.kg import service

router = APIRouter(prefix="/v1/graph")
Id = Path(pattern=r"^[a-z]+:[a-zA-Z0-9-]{1,120}$")


def _on() -> None:
    if not service.enabled():
        raise HTTPException(503, "The connections page is turned off.")
    if not service.available():
        raise HTTPException(503, "The connections data is not available right now. Try again in a few minutes.")


@router.get("/search", dependencies=[Depends(_on)])
def search(q: str = Query(min_length=2, max_length=80), user: dict = Depends(current_user)):
    with db.reader() as c:
        return {"items": service.search(c, q)}


@router.get("/entities/{entity_id}", dependencies=[Depends(_on)])
def entity(entity_id: str = Id, user: dict = Depends(current_user)):
    with db.reader() as c:
        found = service.entity(c, entity_id)
    if not found:
        raise HTTPException(404, "not_found")
    return found


@router.get("/entities/{entity_id}/links", dependencies=[Depends(_on)])
def links(entity_id: str = Id, relation: str = Query(max_length=80), page: int = Query(1, ge=1, le=200), user: dict = Depends(current_user)):
    with db.reader() as c:
        found = service.links(c, entity_id, relation, page)
    if found is None:
        raise HTTPException(400, "unknown_relation")
    return found
