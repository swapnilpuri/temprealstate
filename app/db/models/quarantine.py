"""Phase C SQLAlchemy model: vc.quarantine_event (spec §8.2).

Strictly append-only — never UPDATE an existing row. A PENDING row is inserted when an artifact
enters quarantine; a separate APPROVED/REJECTED row is inserted at decision time. decided_by/
decided_at are nullable because PENDING rows never populate them. See docs/SPEC_DRIFT_LOG.md.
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

_quarantine_decision_pg = sa.Enum(
    "APPROVED", "REJECTED", "AUTO_EXPIRED", "PENDING",
    name="quarantine_decision_enum", schema=SCHEMA, create_type=False,
)


class QuarantineDecision(str, enum.Enum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    AUTO_EXPIRED = "AUTO_EXPIRED"
    PENDING = "PENDING"


class QuarantineEvent(Base):
    """spec §8.2. Retained permanently — survives vault sealing and artifact deletion
    (artifact_id FK is RESTRICT, tombstone preserved)."""
    __tablename__ = "quarantine_event"
    __table_args__ = (
        sa.Index("ix_quarantine_event_artifact", "artifact_id"),
        sa.Index("ix_quarantine_event_vault", "vault_id"),
        {"schema": SCHEMA},
    )

    event_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    artifact_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.artifact.artifact_id", ondelete="RESTRICT"),
        nullable=False,
    )
    vault_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.vault.vault_id", ondelete="RESTRICT"),
        nullable=False,
    )
    quarantine_reason: Mapped[str] = mapped_column(sa.Text, nullable=False)
    sender: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    original_filename: Mapped[str] = mapped_column(sa.Text, nullable=False)
    decision: Mapped[str] = mapped_column(_quarantine_decision_pg, nullable=False, default="PENDING")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=True)
    assigned_context_value: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
