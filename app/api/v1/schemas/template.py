"""Pydantic schemas for access group template endpoints (Phase D, spec §10.4-§10.6)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

AccessLevelLiteral = Literal["FULL", "CONFIGURABLE", "NONE"]


class TemplateMembershipSpec(BaseModel):
    role_label: str = Field(..., min_length=1)
    access_level: AccessLevelLiteral


class TemplateGroupSpec(BaseModel):
    group_name: str = Field(..., min_length=1)
    sort_order: int = 0
    memberships: list[TemplateMembershipSpec] = Field(default_factory=list)


class CreateTemplateRequest(BaseModel):
    template_name: str = Field(..., min_length=1)
    groups: list[TemplateGroupSpec] = Field(default_factory=list)


class CloneTemplateRequest(BaseModel):
    source_template_id: uuid.UUID
    new_name: str = Field(..., min_length=1)


class PatchTemplateMembershipRequest(BaseModel):
    access_level: AccessLevelLiteral


class SyncTemplateRequest(BaseModel):
    template_id: uuid.UUID


class TemplateResponse(BaseModel):
    template_id: uuid.UUID
    template_name: str
    template_scope: str
    owner_app_id: uuid.UUID | None
    cloned_from_template_id: uuid.UUID | None
    is_active: bool
    created_at: datetime
