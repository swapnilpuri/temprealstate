"""Pydantic request/response schemas for vault and subscription endpoints (Phase A)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Vault
# ---------------------------------------------------------------------------

class CreateVaultRequest(BaseModel):
    anchor_id: uuid.UUID
    slug_suggestion: str | None = None
    template_id: uuid.UUID | None = None    # Phase D wires template application; accepted now
    consumer_metadata: dict[str, Any] | None = None


class VaultResponse(BaseModel):
    vault_id: uuid.UUID
    email_slug: str
    url_slug: str
    vault_status: str
    storage_bytes: int
    created_at: datetime
    sealed_at: datetime | None = None
    consumer_metadata: dict[str, Any] | None = None
    result: Literal["CREATED", "VAULT_EXISTS"] = "CREATED"
    subscriptions: list["SubscriptionResponse"] = []  # non-empty only when result=VAULT_EXISTS


class PatchVaultRequest(BaseModel):
    """Only consumer_metadata may be patched (spec §18.2 — 'consumer_metadata only').

    email_slug / url_slug are declared here so Pydantic won't silently drop them. The endpoint
    handler checks for them and returns HTTP 400 IMMUTABLE_FIELD (spec §3.2) before the service
    is called, giving the correct error code instead of Pydantic's 422.
    """
    consumer_metadata: dict[str, Any] | None = None
    email_slug: str | None = None   # accepted by schema, rejected with 400 in endpoint
    url_slug: str | None = None     # same

    model_config = {"extra": "ignore"}


class SealVaultRequest(BaseModel):
    reason_code: str | None = None


class SealVaultResponse(BaseModel):
    vault_id: uuid.UUID
    vault_status: Literal["SEALED"] = "SEALED"
    sealed_at: datetime


# ---------------------------------------------------------------------------
# Subscription
# ---------------------------------------------------------------------------

class SubscriptionResponse(BaseModel):
    id: uuid.UUID
    vault_id: uuid.UUID
    subscription_id: str
    authorized_by: uuid.UUID
    authorized_at: datetime
    status: str
    status_changed_at: datetime | None = None


class RegisterSubscriptionRequest(BaseModel):
    subscription_id: str = Field(..., min_length=1)
    authorized_at: str    # ISO 8601 — Manifest-provided, included in the signed payload
    manifest_signature: str


class PatchSubscriptionRequest(BaseModel):
    status: Literal["ACTIVE", "INACTIVE", "REVOKED"]
    manifest_signature: str
    reason_code: str | None = None


# ---------------------------------------------------------------------------
# Audit log / export / telemetry (Phase E)
# ---------------------------------------------------------------------------

class AuditLogEntryResponse(BaseModel):
    log_id: uuid.UUID
    audit_actor_id: uuid.UUID
    event_type: str
    artifact_id: uuid.UUID | None
    event_data: dict[str, Any]
    occurred_at: datetime


class AuditLogPageResponse(BaseModel):
    items: list[AuditLogEntryResponse]
    next_cursor: str | None


class VaultTelemetryResponse(BaseModel):
    vault_id: uuid.UUID
    storage_bytes: int
    artifact_count: int
    active_artifact_count: int
    quarantined_artifact_count: int
