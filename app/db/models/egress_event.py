"""Phase E SQLAlchemy model: vc.egress_event (spec §12.1). Append-only — written BEFORE the
egress operation executes; if the write fails, the operation does not proceed.

Field name note: spec §12.1 literally names the actor column `user_id`, unlike every other
table in this codebase which uses `audit_actor_id`. Kept exact per CLAUDE.md ("match field
names exactly... don't rename for cleaner code") even though it stores the same pseudonymous
audit_actor_id value as everywhere else — never a real user_id (Principle 5).
"""

import enum
import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import ForeignKey, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

SCHEMA = "vc"

_egress_operation_type_pg = sa.Enum(
    "DOWNLOAD", "BATCH_DOWNLOAD", "EMAIL_SHARE", "CROSS_VAULT_COPY",
    name="egress_operation_type_enum", schema=SCHEMA, create_type=False,
)


class EgressOperationType(str, enum.Enum):
    DOWNLOAD = "DOWNLOAD"
    BATCH_DOWNLOAD = "BATCH_DOWNLOAD"
    EMAIL_SHARE = "EMAIL_SHARE"
    CROSS_VAULT_COPY = "CROSS_VAULT_COPY"


class EgressEvent(Base):
    """spec §12.1."""
    __tablename__ = "egress_event"
    __table_args__ = (
        sa.Index("ix_egress_event_vault", "vault_id"),
        sa.Index("ix_egress_event_artifact", "artifact_id"),
        {"schema": SCHEMA},
    )

    event_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vault_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vc.vault.vault_id", ondelete="RESTRICT"), nullable=False,
    )
    artifact_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vc.artifact.artifact_id", ondelete="RESTRICT"), nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    operation_type: Mapped[str] = mapped_column(_egress_operation_type_pg, nullable=False)
    target_email: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    target_vault_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vc.vault.vault_id", ondelete="SET NULL"), nullable=True,
    )
    occurred_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )
