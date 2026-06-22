"""Phase C — quarantine zone + parse request tables.

Revision ID: 0003
Revises: 0002
Create Date: 2026-06-21

Creates:
  vc.quarantine_event   spec §8.2
  vc.parse_request      spec §15.1
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ENUM as PGENUM
from sqlalchemy.dialects.postgresql import UUID as PGUUID

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TYPE vc.quarantine_decision_enum AS ENUM "
        "('APPROVED', 'REJECTED', 'AUTO_EXPIRED', 'PENDING')"
    )
    op.execute(
        "CREATE TYPE vc.parse_request_status_enum AS ENUM "
        "('PENDING', 'PROCESSING', 'COMPLETED', 'FAILED')"
    )

    # postgresql.ENUM (PGENUM), not generic sa.Enum — see 0001's upgrade() docstring note.
    quarantine_decision = PGENUM(
        "APPROVED", "REJECTED", "AUTO_EXPIRED", "PENDING",
        name="quarantine_decision_enum", schema="vc", create_type=False,
    )
    parse_request_status = PGENUM(
        "PENDING", "PROCESSING", "COMPLETED", "FAILED",
        name="parse_request_status_enum", schema="vc", create_type=False,
    )

    # vc.quarantine_event — spec §8.2
    op.create_table(
        "quarantine_event",
        sa.Column("event_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("artifact_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("vault_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("quarantine_reason", sa.Text, nullable=False),
        sa.Column("sender", sa.Text, nullable=True),
        sa.Column("original_filename", sa.Text, nullable=False),
        sa.Column("decision", quarantine_decision, nullable=False, server_default="PENDING"),
        sa.Column("decided_by", PGUUID(as_uuid=True), nullable=True),
        sa.Column("decided_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("assigned_context_value", sa.Text, nullable=True),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["vc.artifact.artifact_id"], ondelete="RESTRICT", name="fk_quarantine_event_artifact",
        ),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vc.vault.vault_id"], ondelete="RESTRICT", name="fk_quarantine_event_vault",
        ),
        schema="vc",
    )
    op.create_index("ix_quarantine_event_artifact", "quarantine_event", ["artifact_id"], schema="vc")
    op.create_index("ix_quarantine_event_vault", "quarantine_event", ["vault_id"], schema="vc")

    # vc.parse_request — spec §15.1
    op.create_table(
        "parse_request",
        sa.Column("request_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("artifact_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("vault_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("context_token", sa.Text, nullable=False),
        sa.Column("taxonomy_config_id", sa.Text, nullable=False),
        sa.Column("requested_by", PGUUID(as_uuid=True), nullable=False),
        sa.Column("requested_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("triggered_by_tag", sa.Text, nullable=True),
        sa.Column("status", parse_request_status, nullable=False, server_default="PENDING"),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["vc.artifact.artifact_id"], ondelete="RESTRICT", name="fk_parse_request_artifact",
        ),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vc.vault.vault_id"], ondelete="RESTRICT", name="fk_parse_request_vault",
        ),
        schema="vc",
    )
    op.create_index("ix_parse_request_artifact", "parse_request", ["artifact_id"], schema="vc")
    op.create_index("ix_parse_request_vault", "parse_request", ["vault_id"], schema="vc")


def downgrade() -> None:
    op.drop_index("ix_parse_request_vault", table_name="parse_request", schema="vc")
    op.drop_index("ix_parse_request_artifact", table_name="parse_request", schema="vc")
    op.drop_table("parse_request", schema="vc")
    op.drop_index("ix_quarantine_event_vault", table_name="quarantine_event", schema="vc")
    op.drop_index("ix_quarantine_event_artifact", table_name="quarantine_event", schema="vc")
    op.drop_table("quarantine_event", schema="vc")
    op.execute("DROP TYPE vc.parse_request_status_enum")
    op.execute("DROP TYPE vc.quarantine_decision_enum")
