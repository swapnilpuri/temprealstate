"""Pydantic schemas for parse request endpoints (Phase C, spec §15)."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class CreateParseRequestRequest(BaseModel):
    context_token: str = Field(..., min_length=1)
    taxonomy_config_id: str = Field(..., min_length=1)
    triggered_by_tag: str | None = None


class ParseRequestResponse(BaseModel):
    request_id: uuid.UUID
    artifact_id: uuid.UUID
    vault_id: uuid.UUID
    context_token: str
    taxonomy_config_id: str
    requested_by: uuid.UUID
    requested_at: datetime
    triggered_by_tag: str | None
    status: str
