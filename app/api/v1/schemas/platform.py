"""Pydantic schemas for platform:read endpoints (Management Portal only, spec §18.2)."""

import uuid
from datetime import datetime

from pydantic import BaseModel


class PlatformVaultSummary(BaseModel):
    vault_id: uuid.UUID
    owner_user_id: uuid.UUID
    email_slug: str
    vault_status: str
    storage_bytes: int
    created_at: datetime


class PlatformVaultListResponse(BaseModel):
    items: list[PlatformVaultSummary]
    next_cursor: uuid.UUID | None


class PlatformMetricsResponse(BaseModel):
    total_vaults: int
    sealed_vaults: int
    operational_vaults: int
    total_storage_bytes: int


class PlatformUserSummary(BaseModel):
    owner_user_id: uuid.UUID
    vault_count: int
