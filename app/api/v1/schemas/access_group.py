"""Pydantic schemas for access group endpoints (Phase D, spec §10)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

AccessLevelLiteral = Literal["FULL", "CONFIGURABLE", "NONE"]


class CreateAccessGroupRequest(BaseModel):
    group_name: str = Field(..., min_length=1)


class PatchAccessGroupRequest(BaseModel):
    group_name: str = Field(..., min_length=1)


class AddMemberRequest(BaseModel):
    role_label: str = Field(..., min_length=1)
    access_level: AccessLevelLiteral


class AccessGroupResponse(BaseModel):
    group_id: uuid.UUID
    vault_id: uuid.UUID
    group_name: str
    source_template_id: uuid.UUID | None
    created_at: datetime


class AccessGroupMembershipResponse(BaseModel):
    membership_id: uuid.UUID
    group_id: uuid.UUID
    role_label: str
    access_level: str
