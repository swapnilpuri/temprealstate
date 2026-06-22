"""Phase C SQLAlchemy model: vc.parse_request (spec §15.1)."""

import enum
import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import ForeignKey, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

SCHEMA = "vc"

_parse_request_status_pg = sa.Enum(
    "PENDING", "PROCESSING", "COMPLETED", "FAILED",
    name="parse_request_status_enum", schema=SCHEMA, create_type=False,
)


class ParseRequestStatus(str, enum.Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ParseRequest(Base):
    """spec §15.1. Created by POST /v1/artifacts/{id}/parse-requests; never on quarantined artifacts."""
    __tablename__ = "parse_request"
    __table_args__ = (
        sa.Index("ix_parse_request_artifact", "artifact_id"),
        sa.Index("ix_parse_request_vault", "vault_id"),
        {"schema": SCHEMA},
    )

    request_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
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
    context_token: Mapped[str] = mapped_column(sa.Text, nullable=False)
    taxonomy_config_id: Mapped[str] = mapped_column(sa.Text, nullable=False)
    requested_by: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )
    triggered_by_tag: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    status: Mapped[str] = mapped_column(_parse_request_status_pg, nullable=False, default="PENDING")
