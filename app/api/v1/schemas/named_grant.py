"""Pydantic schemas for named user grant endpoints (Phase D, spec §17)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

AccessLevelLiteral = Literal["FULL", "CONFIGURABLE", "NONE"]


class CreateGrantRequest(BaseModel):
    grantee_audit_actor_id: uuid.UUID
    access_level: AccessLevelLiteral
    expires_at: datetime


class GrantResponse(BaseModel):
    grant_id: uuid.UUID
    artifact_id: uuid.UUID
    vault_id: uuid.UUID
    grantee_audit_actor_id: uuid.UUID
    access_level: str
    granted_by: uuid.UUID
    granted_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    revoked_by: uuid.UUID | None
