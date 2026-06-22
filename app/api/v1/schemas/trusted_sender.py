"""Pydantic schemas for trusted sender whitelist endpoints (spec §16, §18.2)."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class AddTrustedSenderRequest(BaseModel):
    sender_pattern: str = Field(..., min_length=1)


class TrustedSenderResponse(BaseModel):
    whitelist_id: uuid.UUID
    vault_id: uuid.UUID
    sender_pattern: str
    added_by: uuid.UUID
    added_at: datetime
