"""Pydantic schemas for ingress alias endpoints (Phase B)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class CreateAliasRequest(BaseModel):
    alias_slug: str = Field(..., min_length=3, max_length=64)
    context_token: str = Field(..., min_length=1)


class PatchAliasRequest(BaseModel):
    status: Literal["INACTIVE"]  # only ACTIVE→INACTIVE transition permitted via API (spec §5.1)


class AliasResponse(BaseModel):
    alias_id: uuid.UUID
    vault_id: uuid.UUID
    alias_slug: str
    context_token: str
    status: str
    created_at: datetime
    deactivated_at: datetime | None
