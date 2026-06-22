"""Phase A SQLAlchemy models: vc.vault, vc.vault_status_history, vc.vault_subscriptions.

Also includes vc.vault_partition and vc.vault_audit_log, which are required for the vault creation
transaction (spec §3.3 steps 8–9) even though their *full* CRUD APIs land in Phase D/E respectively.
See docs/SPEC_DRIFT_LOG.md for the rationale.
"""

import enum
import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import ForeignKey, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

SCHEMA = "vc"

# PostgreSQL native enum types — `create_type=False` because the migration creates them explicitly.
_vault_status_pg = sa.Enum(
    "OPERATIONAL", "SEALED",
    name="vault_status_enum", schema=SCHEMA, create_type=False,
)
_subscription_status_pg = sa.Enum(
    "ACTIVE", "INACTIVE", "REVOKED",
    name="subscription_status_enum", schema=SCHEMA, create_type=False,
)


class VaultStatus(str, enum.Enum):
    OPERATIONAL = "OPERATIONAL"
    SEALED = "SEALED"


class SubscriptionStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    REVOKED = "REVOKED"


class Vault(Base):
    """spec §3.1"""
    __tablename__ = "vault"
    __table_args__ = (
        sa.UniqueConstraint("owner_user_id", "anchor_id", name="uq_vault_owner_anchor"),
        sa.CheckConstraint("storage_bytes >= 0", name="ck_vault_storage_bytes_nonneg"),
        {"schema": SCHEMA},
    )

    vault_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    anchor_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    email_slug: Mapped[str] = mapped_column(sa.Text, nullable=False, unique=True)
    url_slug: Mapped[str] = mapped_column(sa.Text, nullable=False, unique=True)
    vault_status: Mapped[str] = mapped_column(_vault_status_pg, nullable=False, default="OPERATIONAL")
    storage_bytes: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, default=0)
    last_activity_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=True)
    consumer_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )
    sealed_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=True)
    # restored_* fields are written by engineering runbook ONLY — never by application code (spec §3.1)
    restored_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=True)
    restored_by: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    restored_reason: Mapped[str | None] = mapped_column(sa.Text, nullable=True)


class VaultStatusHistory(Base):
    """Append-only vault state transition log (spec §3.5). Never updated or deleted."""
    __tablename__ = "vault_status_history"
    __table_args__ = {"schema": SCHEMA}

    history_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vault_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.vault.vault_id", ondelete="RESTRICT"),
        nullable=False,
    )
    from_status: Mapped[str | None] = mapped_column(_vault_status_pg, nullable=True)
    to_status: Mapped[str] = mapped_column(_vault_status_pg, nullable=False)
    triggered_by_audit_actor_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    triggered_by_event: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    reason_code: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    transitioned_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )


class VaultSubscription(Base):
    """spec §4.3. INACTIVE/REVOKED are access states — never data states (spec §4.5)."""
    __tablename__ = "vault_subscriptions"
    __table_args__ = (
        sa.UniqueConstraint("vault_id", "subscription_id", name="uq_vault_subscription"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vault_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.vault.vault_id", ondelete="CASCADE"),
        nullable=False,
    )
    subscription_id: Mapped[str] = mapped_column(sa.Text, nullable=False)
    authorized_by: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    authorized_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )
    status: Mapped[str] = mapped_column(_subscription_status_pg, nullable=False, default="ACTIVE")
    status_changed_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=True)
    manifest_signature: Mapped[str | None] = mapped_column(sa.Text, nullable=True)


class VaultPartition(Base):
    """spec §9.1. Table created in Phase A because the vault creation transaction (§3.3 step 8)
    inserts the root partition atomically. Full partition CRUD API lands in Phase D."""
    __tablename__ = "vault_partition"
    __table_args__ = (
        sa.UniqueConstraint("vault_id", "partition_name", name="uq_partition_name_per_vault"),
        {"schema": SCHEMA},
    )

    partition_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vault_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.vault.vault_id", ondelete="CASCADE"),
        nullable=False,
    )
    partition_name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    parent_partition_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.vault_partition.partition_id", ondelete="RESTRICT"),
        nullable=True,
    )
    is_root: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )
    created_by: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    consumer_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class VaultAuditLog(Base):
    """Append-only audit trail (spec §14.1). Never updated or deleted — survives SEALED permanently.
    Stores pseudonymous audit_actor_ids only — never real user_ids (spec §14).
    Table created in Phase A because vault creation writes two rows atomically (spec §3.3 steps 9–10).
    vault_id is nullable for the three template-lifecycle event types, which have no owning vault
    (see SPEC_DRIFT_LOG.md) — every other event type always sets it."""
    __tablename__ = "vault_audit_log"
    __table_args__ = (
        sa.Index("ix_vault_audit_log_vault_occurred", "vault_id", "occurred_at"),
        {"schema": SCHEMA},
    )

    log_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Nullable for platform/consumer-scoped events with no single owning vault (TEMPLATE_CREATED,
    # TEMPLATE_CLONED, TEMPLATE_DEACTIVATED) — see SPEC_DRIFT_LOG.md. All other event types set this.
    vault_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.vault.vault_id", ondelete="RESTRICT"),
        nullable=True,
    )
    audit_actor_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(sa.Text, nullable=False)
    artifact_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    event_data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )
