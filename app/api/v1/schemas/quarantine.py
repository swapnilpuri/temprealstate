"""Pydantic schemas for quarantine disposition endpoints (Phase C, spec §8)."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class AssignContextRequest(BaseModel):
    assigned_context: str = Field(..., min_length=1)


class QuarantinedArtifactResponse(BaseModel):
    artifact_id: uuid.UUID
    vault_id: uuid.UUID
    ingress_channel: str
    ingress_context: str | None
    assigned_context: str | None
    artifact_status: str
    quarantine_reason: str | None
    original_filename: str
    mime_type: str
    size_bytes: int
    sender_address: str | None
    received_at: datetime
    consumer_metadata: dict[str, Any] | None
