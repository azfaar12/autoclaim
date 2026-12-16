from __future__ import annotations
import uuid
from pydantic import BaseModel, Field


class InvestigationIn(BaseModel):
    conversation_id: uuid.UUID
    request_id: str = Field(min_length=8, max_length=64)
    message: str = Field(min_length=1, max_length=1000)
    retry: bool = False
    filters: dict | None = None


