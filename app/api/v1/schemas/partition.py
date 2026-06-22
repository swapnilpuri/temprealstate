"""Pydantic schemas for vault partition endpoints (Phase D, spec §9)."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class CreatePartitionRequest(BaseModel):
    partition_name: str = Field(..., min_length=1)
    parent_partition_id: uuid.UUID | None = None
    consumer_metadata: dict[str, Any] | None = None


class PatchPartitionRequest(BaseModel):
    partition_name: str | None = None
    parent_partition_id: uuid.UUID | None = None
    consumer_metadata: dict[str, Any] | None = None


class PartitionResponse(BaseModel):
    partition_id: uuid.UUID
    vault_id: uuid.UUID
    partition_name: str
    parent_partition_id: uuid.UUID | None
    is_root: bool
    created_at: datetime
    consumer_metadata: dict[str, Any] | None
