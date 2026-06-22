"""Vault endpoints — Phase A (spec §18.2).

Endpoints: POST /v1/vaults, GET /v1/vaults/{id}, PATCH /v1/vaults/{id},
           POST /v1/vaults/{id}/seal.

CRITICAL: POST /v1/vaults/{id}/unseal does NOT exist and will never be added (spec §3.4).
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas.vault import (
    AuditLogEntryResponse,
    AuditLogPageResponse,
    CreateVaultRequest,
    PatchVaultRequest,
    SealVaultRequest,
    SealVaultResponse,
    SubscriptionResponse,
    VaultResponse,
    VaultTelemetryResponse,
)
from app.core.auth import JWTClaims
from app.core.deps import get_event_bus_redis, require_scope, require_vault_scope
from app.db.session import get_session
from app.services.audit import AuditService
from app.services.vault import VaultService

router = APIRouter(tags=["vaults"])


def _vault_to_response(vault, result: str = "CREATED") -> dict[str, Any]:
    return {
        "vault_id": vault.vault_id,
        "email_slug": vault.email_slug,
        "url_slug": vault.url_slug,
        "vault_status": vault.vault_status,
        "storage_bytes": vault.storage_bytes,
        "created_at": vault.created_at,
        "sealed_at": vault.sealed_at,
        "consumer_metadata": vault.consumer_metadata,
        "result": result,
    }


@router.post("/vaults", response_model=VaultResponse, status_code=200)
async def create_vault(
    body: CreateVaultRequest,
    claims: JWTClaims = Depends(require_scope("vault:create")),
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
):
    """Create a vault (spec §3.3).

    Gate 2 is SKIPPED for this endpoint — the vault doesn't exist yet.
    On UNIQUE(owner_user_id, anchor_id) collision: HTTP 200 VAULT_EXISTS with existing vault + subscriptions.
    """
    service = VaultService(session, event_bus)
    vault, subs, vault_exists = await service.create_vault(
        anchor_id=body.anchor_id,
        claims=claims,
        slug_suggestion=body.slug_suggestion,
        template_id=body.template_id,
        consumer_metadata=body.consumer_metadata,
    )

    if vault_exists:
        return VaultResponse(
            **_vault_to_response(vault, "VAULT_EXISTS"),
            subscriptions=[
                SubscriptionResponse(
                    id=s.id,
                    vault_id=s.vault_id,
                    subscription_id=s.subscription_id,
                    authorized_by=s.authorized_by,
                    authorized_at=s.authorized_at,
                    status=s.status,
                    status_changed_at=s.status_changed_at,
                )
                for s in subs
            ],
        )

    return VaultResponse(**_vault_to_response(vault, "CREATED"))


@router.get("/vaults/{vault_id}", response_model=VaultResponse)
async def get_vault(
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:read"))],
):
    """Get vault details (spec §18.2). Gate 2 enforced via require_vault_scope."""
    vault, _ = vault_and_claims
    return VaultResponse(**_vault_to_response(vault))


@router.patch("/vaults/{vault_id}", response_model=VaultResponse)
async def patch_vault(
    body: PatchVaultRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:write"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
):
    """Patch vault — consumer_metadata only (spec §18.2).

    Slug fields (email_slug, url_slug) are immutable — HTTP 400 IMMUTABLE_FIELD (spec §3.2).
    """
    if body.email_slug is not None or body.url_slug is not None:
        raise HTTPException(
            400,
            {"error": {"code": "IMMUTABLE_FIELD", "message": "email_slug and url_slug are immutable and cannot be patched (spec §3.2)", "details": None}},
        )
    vault, claims = vault_and_claims
    service = VaultService(session, event_bus)
    updated = await service.patch_vault(vault, body.consumer_metadata)
    return VaultResponse(**_vault_to_response(updated))


@router.post("/vaults/{vault_id}/seal", response_model=SealVaultResponse)
async def seal_vault(
    body: SealVaultRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
):
    """Seal a vault (spec §3.4). Irreversible via API — no unseal endpoint exists."""
    vault, claims = vault_and_claims
    service = VaultService(session, event_bus)
    sealed = await service.seal_vault(vault, claims, body.reason_code)
    return SealVaultResponse(vault_id=sealed.vault_id, sealed_at=sealed.sealed_at)


@router.get("/vaults/{vault_id}/telemetry", response_model=VaultTelemetryResponse)
async def get_vault_telemetry(
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:read"))],
    session: AsyncSession = Depends(get_session),
):
    """spec §11, §18.2. Allowed on SEALED vaults (spec §3.4 — telemetry query permitted)."""
    vault, _ = vault_and_claims
    service = AuditService(session)
    return VaultTelemetryResponse(**await service.get_telemetry(vault))


@router.get("/vaults/{vault_id}/audit-log", response_model=AuditLogPageResponse)
async def get_audit_log(
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    limit: int = 50,
    cursor: str | None = None,
    session: AsyncSession = Depends(get_session),
):
    """spec §14, §18.1 cursor pagination, §18.2. Allowed on SEALED vaults (spec §3.4)."""
    vault, _ = vault_and_claims
    service = AuditService(session)
    rows, next_cursor = await service.query_audit_log(vault.vault_id, limit, cursor)
    return AuditLogPageResponse(
        items=[
            AuditLogEntryResponse(
                log_id=r.log_id,
                audit_actor_id=r.audit_actor_id,
                event_type=r.event_type,
                artifact_id=r.artifact_id,
                event_data=r.event_data,
                occurred_at=r.occurred_at,
            )
            for r in rows
        ],
        next_cursor=next_cursor,
    )


@router.get("/vaults/{vault_id}/export")
async def export_vault(
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
):
    """Full vault data export (spec §14.2 VAULT_DATA_EXPORTED, §18.2). Allowed on SEALED vaults."""
    vault, claims = vault_and_claims
    service = AuditService(session)
    return await service.export_vault(vault, claims)
