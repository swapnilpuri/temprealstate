"""Phase D SQLAlchemy model: vc.named_user_grant (spec §17)."""

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import ForeignKey, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.access_group import _access_level_pg

SCHEMA = "vc"


class NamedUserGrant(Base):
    """spec §17. Maximum 90 days from granted_at — enforced in app/services/named_grant.py."""
    __tablename__ = "named_user_grant"
    __table_args__ = (
        sa.Index("ix_named_user_grant_artifact", "artifact_id"),
        sa.Index("ix_named_user_grant_grantee", "grantee_audit_actor_id"),
        {"schema": SCHEMA},
    )

    grant_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    artifact_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vc.artifact.artifact_id", ondelete="CASCADE"), nullable=False,
    )
    vault_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vc.vault.vault_id", ondelete="RESTRICT"), nullable=False,
    )
    grantee_audit_actor_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    access_level: Mapped[str] = mapped_column(_access_level_pg, nullable=False)
    granted_by: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    granted_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )
    expires_at: Mapped[datetime] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=True)
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
