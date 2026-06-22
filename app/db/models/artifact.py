"""Phase B SQLAlchemy models: vc.ingress_alias, vc.artifact, vc.trusted_sender_whitelist."""

import enum
import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import ForeignKey, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

SCHEMA = "vc"

_alias_status_pg = sa.Enum("ACTIVE", "INACTIVE", name="alias_status_enum", schema=SCHEMA, create_type=False)
_ingress_channel_pg = sa.Enum(
    "EMAIL_BASE", "EMAIL_ALIAS", "WEB_OAUTH", "WEB_VSUT", "API", "CROSS_VAULT",
    name="ingress_channel_enum", schema=SCHEMA, create_type=False,
)
_artifact_status_pg = sa.Enum(
    "QUARANTINED", "ACTIVE", "SOFT_DELETED", "TOMBSTONE",
    name="artifact_status_enum", schema=SCHEMA, create_type=False,
)


class AliasStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


class IngressChannel(str, enum.Enum):
    EMAIL_BASE = "EMAIL_BASE"
    EMAIL_ALIAS = "EMAIL_ALIAS"
    WEB_OAUTH = "WEB_OAUTH"
    WEB_VSUT = "WEB_VSUT"
    API = "API"
    CROSS_VAULT = "CROSS_VAULT"


class ArtifactStatus(str, enum.Enum):
    QUARANTINED = "QUARANTINED"
    ACTIVE = "ACTIVE"
    SOFT_DELETED = "SOFT_DELETED"
    TOMBSTONE = "TOMBSTONE"


class IngressAlias(Base):
    """spec §5.1. alias_slug is immutable once created (spec §5.1)."""
    __tablename__ = "ingress_alias"
    __table_args__ = (
        sa.UniqueConstraint("alias_slug", name="uq_ingress_alias_slug"),
        sa.Index("ix_ingress_alias_vault", "vault_id"),
        {"schema": SCHEMA},
    )

    alias_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vault_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.vault.vault_id", ondelete="CASCADE"),
        nullable=False,
    )
    alias_slug: Mapped[str] = mapped_column(sa.Text, nullable=False)
    context_token: Mapped[str] = mapped_column(sa.Text, nullable=False)
    status: Mapped[str] = mapped_column(_alias_status_pg, nullable=False, default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )
    created_by: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    deactivated_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=True)


class Artifact(Base):
    """spec §7.1.

    ingress_context is IMMUTABLE — set once at ingress, never modified (spec §7.1).
    effective_ingress_context is COALESCE(assigned_context, ingress_context) — computed at query time.
    access_group_id FK deferred to Phase D (vc.access_group does not exist in Phase B).
    """
    __tablename__ = "artifact"
    __table_args__ = (
        sa.Index("ix_artifact_vault_received", "vault_id", "received_at"),
        sa.Index("ix_artifact_vault_status", "vault_id", "artifact_status"),
        sa.Index("ix_artifact_tags", "tags", postgresql_using="gin"),
        {"schema": SCHEMA},
    )

    artifact_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vault_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.vault.vault_id", ondelete="RESTRICT"),
        nullable=False,
    )
    partition_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.vault_partition.partition_id", ondelete="RESTRICT"),
        nullable=True,
    )
    # FK to vc.access_group added in Phase D migration
    access_group_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    ingress_channel: Mapped[str] = mapped_column(_ingress_channel_pg, nullable=False)
    ingress_context: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    assigned_context: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    artifact_status: Mapped[str] = mapped_column(_artifact_status_pg, nullable=False, default="QUARANTINED")
    quarantine_reason: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    original_filename: Mapped[str] = mapped_column(sa.Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(sa.Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(sa.BigInteger, nullable=False)
    sha256_hash: Mapped[str] = mapped_column(sa.Text, nullable=False)
    s3_key: Mapped[str] = mapped_column(sa.Text, nullable=False)
    uploader_audit_actor_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    sender_address: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    parent_artifact_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.artifact.artifact_id", ondelete="SET NULL"),
        nullable=True,
    )
    source_vault_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.vault.vault_id", ondelete="SET NULL"),
        nullable=True,
    )
    source_artifact_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.artifact.artifact_id", ondelete="SET NULL"),
        nullable=True,
    )
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(sa.Text), nullable=False, default=list, server_default=text("ARRAY[]::text[]"),
    )
    received_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )
    activated_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=True)
    consumer_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    @property
    def effective_ingress_context(self) -> str | None:
        """COALESCE(assigned_context, ingress_context) — spec §7.1."""
        return self.assigned_context if self.assigned_context is not None else self.ingress_context


class TrustedSenderWhitelist(Base):
    """spec §16. sender_pattern is exact email OR @domain.com suffix."""
    __tablename__ = "trusted_sender_whitelist"
    __table_args__ = (
        sa.UniqueConstraint("vault_id", "sender_pattern", name="uq_trusted_sender_per_vault"),
        sa.Index("ix_trusted_sender_vault", "vault_id"),
        {"schema": SCHEMA},
    )

    whitelist_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vault_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.vault.vault_id", ondelete="CASCADE"),
        nullable=False,
    )
    sender_pattern: Mapped[str] = mapped_column(sa.Text, nullable=False)
    added_by: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    added_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )
