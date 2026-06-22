"""Phase E — egress events, audit log nullable vault_id fix.

Revision ID: 0005
Revises: 0004
Create Date: 2026-06-21

Creates:
  vc.egress_event   spec §12.1

Alters:
  vc.vault_audit_log.vault_id -> nullable. Required so TEMPLATE_CREATED/TEMPLATE_CLONED/
  TEMPLATE_DEACTIVATED (spec §14.2) can be written at all — templates have no owning vault
  (spec §10.4), but vault_audit_log.vault_id was NOT NULL (spec §14.1, §2.2). See
  docs/SPEC_DRIFT_LOG.md for the full contradiction this resolves.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ENUM as PGENUM
from sqlalchemy.dialects.postgresql import UUID as PGUUID

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("vault_audit_log", "vault_id", nullable=True, schema="vc")

    op.execute(
        "CREATE TYPE vc.egress_operation_type_enum AS ENUM "
        "('DOWNLOAD', 'BATCH_DOWNLOAD', 'EMAIL_SHARE', 'CROSS_VAULT_COPY')"
    )
    # postgresql.ENUM (PGENUM), not generic sa.Enum — see 0001's upgrade() docstring note.
    egress_operation_type = PGENUM(
        "DOWNLOAD", "BATCH_DOWNLOAD", "EMAIL_SHARE", "CROSS_VAULT_COPY",
        name="egress_operation_type_enum", schema="vc", create_type=False,
    )

    op.create_table(
        "egress_event",
        sa.Column("event_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("vault_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("artifact_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("user_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("operation_type", egress_operation_type, nullable=False),
        sa.Column("target_email", sa.Text, nullable=True),
        sa.Column("target_vault_id", PGUUID(as_uuid=True), nullable=True),
        sa.Column("occurred_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vc.vault.vault_id"], ondelete="RESTRICT", name="fk_egress_event_vault",
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["vc.artifact.artifact_id"], ondelete="RESTRICT", name="fk_egress_event_artifact",
        ),
        sa.ForeignKeyConstraint(
            ["target_vault_id"], ["vc.vault.vault_id"], ondelete="SET NULL", name="fk_egress_event_target_vault",
        ),
        schema="vc",
    )
    op.create_index("ix_egress_event_vault", "egress_event", ["vault_id"], schema="vc")
    op.create_index("ix_egress_event_artifact", "egress_event", ["artifact_id"], schema="vc")


def downgrade() -> None:
    op.drop_index("ix_egress_event_artifact", table_name="egress_event", schema="vc")
    op.drop_index("ix_egress_event_vault", table_name="egress_event", schema="vc")
    op.drop_table("egress_event", schema="vc")
    op.execute("DROP TYPE vc.egress_operation_type_enum")

    op.alter_column("vault_audit_log", "vault_id", nullable=False, schema="vc")
