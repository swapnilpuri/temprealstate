"""Phase D SQLAlchemy model: vc.artifact_storage_event (spec §11.1). Append-only."""

import enum
import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import ForeignKey, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

SCHEMA = "vc"

_storage_event_type_pg = sa.Enum(
    "UPLOAD", "SOFT_DELETE", "QUARANTINE_REJECT",
    name="storage_event_type_enum", schema=SCHEMA, create_type=False,
)


class StorageEventType(str, enum.Enum):
    UPLOAD = "UPLOAD"
    SOFT_DELETE = "SOFT_DELETE"
    QUARANTINE_REJECT = "QUARANTINE_REJECT"


class ArtifactStorageEvent(Base):
    """spec §11.1. Append-only — authoritative record for billing reconciliation."""
    __tablename__ = "artifact_storage_event"
    __table_args__ = (
        sa.Index("ix_artifact_storage_event_vault", "vault_id"),
        sa.Index("ix_artifact_storage_event_artifact", "artifact_id"),
        {"schema": SCHEMA},
    )

    event_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vault_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vc.vault.vault_id", ondelete="RESTRICT"), nullable=False,
    )
    artifact_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vc.artifact.artifact_id", ondelete="RESTRICT"), nullable=False,
    )
    bytes_delta: Mapped[int] = mapped_column(sa.BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(_storage_event_type_pg, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )
