"""POST /v1/investigations (SSE) and conversation history."""
from __future__ import annotations
import json, uuid
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse

from investigator.api.deps import current_user, service
from investigator.api.schemas import InvestigationIn
from investigator.services.investigation_service import NotFound, Busy

router = APIRouter(prefix="/v1")


def _sse(name: str, data: dict) -> str:
    if name == "ping":
        return ": ping\n\n"
    return f"event: {name}\ndata: {json.dumps(data, default=str)}\n\n"


@router.post("/investigations")
def investigate(body: InvestigationIn, user: dict = Depends(current_user)):
    try:
        events = service.stream(user["sub"], str(body.conversation_id), body.request_id, body.message, body.retry, body.filters)
    except NotFound:
        raise HTTPException(404, "conversation not found")
    except Busy:
        raise HTTPException(409, "a reply is already in progress for this chat")
    gen = (_sse(n, d) for n, d in events)
    return StreamingResponse(gen, media_type="text/event-stream", headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"})


@router.get("/conversations/{conversation_id}/messages")
def messages(conversation_id: uuid.UUID, user: dict = Depends(current_user)):
    try:
        rows = service.load_conversation_messages(user["sub"], str(conversation_id))
    except NotFound:
        raise HTTPException(404, "conversation not found")
    return JSONResponse(json.loads(json.dumps(rows, default=str)))


