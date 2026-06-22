"""Vault service — creation, state machine, subscription management (Phase A).

SQLAlchemy 2.0 auto-begin note: AsyncSession auto-begins a transaction on the first SQL
operation. Services MUST call `await session.commit()` explicitly to persist; `session.begin()`
is never called here because the auto-begun transaction may already be open from dependency
queries (Gate 2 check). publish() is always called AFTER commit — a publish failure must never
roll back a committed transaction (spec §13.3).
"""

import uuid
from datetime import UTC, datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from redis.asyncio import Redis

from app.core.auth import JWTClaims, verify_manifest_signature
from app.db.models.vault import (
    Vault,
    VaultAuditLog,
    VaultPartition,
    VaultStatusHistory,
    VaultSubscription,
    VaultStatus,
    SubscriptionStatus,
)
from app.events.publisher import EventEnvelope, publish
from app.services.slug import InvalidSlugError, generate_base_slug, derive_slug_candidate
from app.services.template import TemplateService


class VaultService:
    def __init__(self, session: AsyncSession, event_bus: Redis) -> None:
        self._session = session
        self._event_bus = event_bus

    # ------------------------------------------------------------------
    # Vault creation (spec §3.3)
    # ------------------------------------------------------------------

    async def create_vault(
        self,
        anchor_id: uuid.UUID,
        claims: JWTClaims,
        slug_suggestion: str | None,
        template_id: uuid.UUID | None,
        consumer_metadata: dict[str, Any] | None,
    ) -> tuple[Vault, list[VaultSubscription], bool]:
        """Create a vault or return the existing one (VAULT_EXISTS short-circuit).

        Returns (vault, subscriptions, vault_exists).
        Raises FastAPI HTTPException on validation failures.
        """
        from fastapi import HTTPException

        owner_user_id = claims.audit_actor_id  # pseudonymous — spec §3.1
        subscription_id = claims.subscription_id

        if not subscription_id:
            raise HTTPException(
                400,
                {"error": {"code": "MISSING_REQUIRED_FIELD", "message": "subscription_id claim missing in token", "details": None}},
            )

        # Step 4: UNIQUE(owner_user_id, anchor_id) short-circuit (spec §3.3 step 4)
        existing = await self._session.scalar(
            select(Vault).where(
                Vault.owner_user_id == owner_user_id,
                Vault.anchor_id == anchor_id,
            )
        )
        if existing is not None:
            subs = list(await self._session.scalars(
                select(VaultSubscription).where(VaultSubscription.vault_id == existing.vault_id)
            ))
            return existing, subs, True

        # Step 5: slug resolution
        try:
            base = generate_base_slug(anchor_id, slug_suggestion)
        except InvalidSlugError as exc:
            raise HTTPException(
                400,
                {"error": {"code": "INVALID_SLUG_FORMAT", "message": str(exc), "details": None}},
            )

        email_slug = await self._resolve_unique_slug(base)
        url_slug = email_slug  # same value for both (spec §3.2)

        # Steps 6–10: all in one auto-begun transaction
        vault_id = uuid.uuid4()
        now = datetime.now(UTC)

        vault = Vault(
            vault_id=vault_id,
            owner_user_id=owner_user_id,
            anchor_id=anchor_id,
            email_slug=email_slug,
            url_slug=url_slug,
            vault_status=VaultStatus.OPERATIONAL.value,
            storage_bytes=0,
            consumer_metadata=consumer_metadata,
            created_at=now,
        )
        self._session.add(vault)

        sub = VaultSubscription(
            vault_id=vault_id,
            subscription_id=subscription_id,
            authorized_by=claims.audit_actor_id,
            authorized_at=now,
            status=SubscriptionStatus.ACTIVE.value,
            manifest_signature=None,  # creator subscription is via JWT — no Manifest signature
        )
        self._session.add(sub)

        # Step 8: root partition
        self._session.add(VaultPartition(
            partition_id=uuid.uuid4(),
            vault_id=vault_id,
            partition_name="root",
            is_root=True,
            created_by=claims.audit_actor_id,
            created_at=now,
        ))

        # Step 8 (cont.): apply access group template, now that Phase D's template tables
        # exist (closes the Phase A drift entry deferring this). No platform-default-template
        # seed mechanism exists yet when template_id is omitted — see SPEC_DRIFT_LOG.md.
        if template_id is not None:
            template_service = TemplateService(self._session)
            template = await template_service.get_template(template_id, claims)
            if not template.is_active:
                raise HTTPException(
                    400,
                    {"error": {"code": "TEMPLATE_INACTIVE", "message": "Inactive templates cannot be referenced at vault creation", "details": None}},
                )
            await template_service.materialize_template_to_vault(vault_id, template_id, claims)

        # Step 9: audit rows — VAULT_CREATED + SUBSCRIPTION_AUTHORIZED (spec §14.2)
        self._session.add(VaultAuditLog(
            vault_id=vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="VAULT_CREATED",
            event_data={
                "anchor_id": str(anchor_id),
                "subscription_id": subscription_id,
                "email_slug": email_slug,
                "url_slug": url_slug,
            },
            occurred_at=now,
        ))
        self._session.add(VaultAuditLog(
            vault_id=vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="SUBSCRIPTION_AUTHORIZED",
            event_data={"subscription_id": subscription_id},
            occurred_at=now,
        ))

        # Step 10: COMMIT — publish is post-commit (spec §13.3)
        await self._session.commit()

        # Step 11: VaultCreated event — non-blocking, failure does NOT roll back (spec §13.3)
        await self._publish_vault_created(vault, sub, claims)

        return vault, [sub], False

    async def _resolve_unique_slug(self, base: str) -> str:
        """Try base, then base-2, base-3 … until a unique slug is found."""
        for attempt in range(100):
            candidate = derive_slug_candidate(base, attempt)
            exists = await self._session.scalar(
                select(Vault).where(
                    (Vault.email_slug == candidate) | (Vault.url_slug == candidate)
                )
            )
            if exists is None:
                return candidate
        raise RuntimeError(f"Could not resolve unique slug after 100 attempts for base '{base}'")

    async def _publish_vault_created(
        self, vault: Vault, sub: VaultSubscription, claims: JWTClaims
    ) -> None:
        await publish(
            EventEnvelope(
                event_type="VaultCreated",
                vault_id=vault.vault_id,
                audit_actor_id=claims.audit_actor_id,
                payload={
                    "vault_id": str(vault.vault_id),
                    "owner_user_id": str(vault.owner_user_id),
                    "anchor_id": str(vault.anchor_id),
                    "email_slug": vault.email_slug,
                    "url_slug": vault.url_slug,
                    "subscription_id": sub.subscription_id,
                },
            ),
            self._event_bus,
        )

    # ------------------------------------------------------------------
    # Vault read
    # ------------------------------------------------------------------

    async def get_vault(self, vault_id: uuid.UUID) -> Vault | None:
        return await self._session.get(Vault, vault_id)

    # ------------------------------------------------------------------
    # Vault patch — consumer_metadata only (spec §18.2)
    # ------------------------------------------------------------------

    async def patch_vault(
        self,
        vault: Vault,
        consumer_metadata: dict[str, Any] | None,
    ) -> Vault:
        from fastapi import HTTPException

        if vault.vault_status == VaultStatus.SEALED.value:
            raise HTTPException(
                409,
                {"error": {"code": "VAULT_SEALED", "message": "Vault is sealed; no writes permitted", "details": None}},
            )
        if consumer_metadata is not None:
            vault.consumer_metadata = consumer_metadata
            await self._session.commit()
        return vault

    # ------------------------------------------------------------------
    # Seal (spec §3.4)
    # ------------------------------------------------------------------

    async def seal_vault(
        self,
        vault: Vault,
        claims: JWTClaims,
        reason_code: str | None,
    ) -> Vault:
        from fastapi import HTTPException

        if vault.vault_status == VaultStatus.SEALED.value:
            raise HTTPException(
                409,
                {"error": {"code": "VAULT_ALREADY_SEALED", "message": "Vault is already sealed", "details": None}},
            )

        now = datetime.now(UTC)
        vault.vault_status = VaultStatus.SEALED.value
        vault.sealed_at = now

        self._session.add(VaultStatusHistory(
            vault_id=vault.vault_id,
            from_status=VaultStatus.OPERATIONAL.value,
            to_status=VaultStatus.SEALED.value,
            triggered_by_audit_actor_id=claims.audit_actor_id,
            reason_code=reason_code,
            transitioned_at=now,
        ))

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="VAULT_SEALED",
            event_data={"reason_code": reason_code},
            occurred_at=now,
        ))

        await self._session.commit()

        await publish(
            EventEnvelope(
                event_type="VaultSealed",
                vault_id=vault.vault_id,
                audit_actor_id=claims.audit_actor_id,
                payload={"vault_id": str(vault.vault_id), "sealed_by": str(claims.audit_actor_id)},
            ),
            self._event_bus,
        )

        return vault


class SubscriptionService:
    def __init__(self, session: AsyncSession, event_bus: Redis) -> None:
        self._session = session
        self._event_bus = event_bus

    async def register_subscription(
        self,
        vault: Vault,
        subscription_id: str,
        authorized_at_iso: str,
        manifest_signature: str,
        claims: JWTClaims,
        cache_redis: Redis,
    ) -> VaultSubscription:
        """Register an additional subscription on an existing vault (spec §4.4)."""
        from fastapi import HTTPException

        if vault.vault_status == VaultStatus.SEALED.value:
            raise HTTPException(
                409,
                {"error": {"code": "VAULT_SEALED", "message": "Vault is sealed; subscription registration not permitted", "details": None}},
            )

        # Verify RS256 signature (spec §4.4 steps 3–5)
        await verify_manifest_signature(
            manifest_signature,
            expected_vault_id=vault.vault_id,
            expected_subscription_id=subscription_id,
            redis=cache_redis,
        )
        _check_authorized_at_window(authorized_at_iso)

        now = datetime.now(UTC)
        sub = VaultSubscription(
            vault_id=vault.vault_id,
            subscription_id=subscription_id,
            authorized_by=claims.audit_actor_id,
            authorized_at=now,
            status=SubscriptionStatus.ACTIVE.value,
            manifest_signature=manifest_signature,
        )
        self._session.add(sub)

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="SUBSCRIPTION_AUTHORIZED",
            event_data={"subscription_id": subscription_id},
            occurred_at=now,
        ))

        await self._session.commit()

        await publish(
            EventEnvelope(
                event_type="SubscriptionAuthorized",
                vault_id=vault.vault_id,
                audit_actor_id=claims.audit_actor_id,
                payload={"vault_id": str(vault.vault_id), "subscription_id": subscription_id},
            ),
            self._event_bus,
        )

        return sub

    async def update_subscription_status(
        self,
        vault: Vault,
        subscription_id: str,
        new_status: str,
        manifest_signature: str,
        reason_code: str | None,
        claims: JWTClaims,
        cache_redis: Redis,
    ) -> VaultSubscription:
        """Change subscription status ACTIVE/INACTIVE/REVOKED (spec §4.5).

        CRITICAL: INACTIVE/REVOKED are access states — vault data is NEVER deleted (spec §4.5).
        """
        from fastapi import HTTPException

        if vault.vault_status == VaultStatus.SEALED.value:
            raise HTTPException(
                409,
                {"error": {"code": "VAULT_SEALED", "message": "Vault is sealed; no writes permitted (spec §3.4)", "details": None}},
            )

        await verify_manifest_signature(
            manifest_signature,
            expected_vault_id=vault.vault_id,
            expected_subscription_id=subscription_id,
            redis=cache_redis,
        )

        sub = await self._session.scalar(
            select(VaultSubscription).where(
                VaultSubscription.vault_id == vault.vault_id,
                VaultSubscription.subscription_id == subscription_id,
            )
        )
        if sub is None:
            raise HTTPException(
                404,
                {"error": {"code": "SUBSCRIPTION_NOT_FOUND", "message": "Subscription not found on this vault", "details": None}},
            )

        if sub.status == SubscriptionStatus.REVOKED.value and new_status != SubscriptionStatus.REVOKED.value:
            raise HTTPException(
                409,
                {"error": {"code": "SUBSCRIPTION_REVOKED", "message": "Revoked subscriptions cannot be re-activated (spec §4.5)", "details": None}},
            )

        previous_status = sub.status
        now = datetime.now(UTC)
        sub.status = new_status
        sub.status_changed_at = now

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="SUBSCRIPTION_STATUS_CHANGED",
            event_data={
                "subscription_id": subscription_id,
                "previous_status": previous_status,
                "new_status": new_status,
                "reason_code": reason_code,
            },
            occurred_at=now,
        ))

        await self._session.commit()

        await publish(
            EventEnvelope(
                event_type="SubscriptionStatusChanged",
                vault_id=vault.vault_id,
                audit_actor_id=claims.audit_actor_id,
                payload={
                    "vault_id": str(vault.vault_id),
                    "subscription_id": subscription_id,
                    "new_status": new_status,
                    "previous_status": previous_status,
                },
            ),
            self._event_bus,
        )

        return sub

    async def list_subscriptions(self, vault_id: uuid.UUID) -> list[VaultSubscription]:
        rows = await self._session.scalars(
            select(VaultSubscription).where(VaultSubscription.vault_id == vault_id)
        )
        return list(rows)


def _check_authorized_at_window(authorized_at_iso: str) -> None:
    """Reject if authorized_at is more than ±5 minutes from server time (spec §4.4 step 5)."""
    from datetime import timedelta
    from fastapi import HTTPException

    try:
        ts = datetime.fromisoformat(authorized_at_iso.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(
            401,
            {"error": {"code": "INVALID_MANIFEST_SIGNATURE", "message": "authorized_at is not valid ISO 8601", "details": None}},
        )

    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)

    delta = abs(datetime.now(UTC) - ts)
    if delta > timedelta(minutes=5):
        raise HTTPException(
            401,
            {"error": {"code": "SIGNATURE_EXPIRED", "message": "authorized_at is outside the ±5 minute replay window (spec §4.4 step 5)", "details": None}},
        )
