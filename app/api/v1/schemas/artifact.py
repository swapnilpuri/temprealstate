"""Pydantic schemas for artifact ingress + read/write endpoints (Phase B, Phase D)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class ArtifactResponse(BaseModel):
    artifact_id: uuid.UUID
    vault_id: uuid.UUID
    partition_id: uuid.UUID | None = None
    access_group_id: uuid.UUID | None = None
    ingress_channel: str
    ingress_context: str | None
    artifact_status: str
    quarantine_reason: str | None
    original_filename: str
    mime_type: str
    size_bytes: int
    sha256_hash: str
    s3_key: str
    tags: list[str]
    received_at: datetime
    activated_at: datetime | None
    deleted_at: datetime | None = None
    consumer_metadata: dict[str, Any] | None


class IngestArtifactForm(BaseModel):
    """Fields parsed from the multipart form body for artifact ingress."""
    context_token: str | None = None
    sha256_hash: str | None = None
    ingress_channel: Literal["WEB_OAUTH", "API"] = "API"
    consumer_metadata: dict[str, Any] | None = None


class PatchArtifactRequest(BaseModel):
    """All fields optional — only fields explicitly present are applied (spec §18.2)."""
    partition_id: uuid.UUID | None = None
    access_group_id: uuid.UUID | None = None
    consumer_metadata: dict[str, Any] | None = None


class AppendTagRequest(BaseModel):
    tag: str = Field(..., min_length=1)
