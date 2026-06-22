"""Pydantic schemas for artifact egress endpoints (Phase E, spec §12)."""

import uuid

from pydantic import BaseModel, Field


class DownloadResponse(BaseModel):
    download_url: str
    expires_in_seconds: int


class BatchDownloadRequest(BaseModel):
    artifact_ids: list[uuid.UUID] = Field(..., min_length=1)


class ShareArtifactRequest(BaseModel):
    target_email: str = Field(..., min_length=3)


class CopyArtifactRequest(BaseModel):
    target_vault_id: uuid.UUID
