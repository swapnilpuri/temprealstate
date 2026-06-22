"""Phase B — artifact ingress tables.

Revision ID: 0002
Revises: 0001
Create Date: 2026-06-21

Creates:
  vc.ingress_alias            spec §5.1
  vc.artifact                 spec §7.1  (access_group_id FK deferred to Phase D — see SPEC_DRIFT_LOG)
  vc.trusted_sender_whitelist spec §16
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import ENUM as PGENUM
from sqlalchemy.dialects.postgresql import UUID as PGUUID

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TYPE vc.alias_status_enum AS ENUM ('ACTIVE', 'INACTIVE')")
    op.execute(
        "CREATE TYPE vc.ingress_channel_enum AS ENUM "
        "('EMAIL_BASE', 'EMAIL_ALIAS', 'WEB_OAUTH', 'WEB_VSUT', 'API', 'CROSS_VAULT')"
    )
    op.execute(
        "CREATE TYPE vc.artifact_status_enum AS ENUM "
        "('QUARANTINED', 'ACTIVE', 'SOFT_DELETED', 'TOMBSTONE')"
    )

    # postgresql.ENUM (PGENUM), not generic sa.Enum — see 0001's upgrade() docstring note.
    alias_status = PGENUM("ACTIVE", "INACTIVE", name="alias_status_enum", schema="vc", create_type=False)
    ingress_channel = PGENUM(
        "EMAIL_BASE", "EMAIL_ALIAS", "WEB_OAUTH", "WEB_VSUT", "API", "CROSS_VAULT",
        name="ingress_channel_enum", schema="vc", create_type=False,
    )
    artifact_status = PGENUM(
        "QUARANTINED", "ACTIVE", "SOFT_DELETED", "TOMBSTONE",
        name="artifact_status_enum", schema="vc", create_type=False,
    )

    # vc.ingress_alias — spec §5.1
    op.create_table(
        "ingress_alias",
        sa.Column("alias_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("vault_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("alias_slug", sa.Text, nullable=False),
        sa.Column("context_token", sa.Text, nullable=False),
        sa.Column("status", alias_status, nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_by", PGUUID(as_uuid=True), nullable=False),
        sa.Column("deactivated_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vc.vault.vault_id"], ondelete="CASCADE", name="fk_ingress_alias_vault",
        ),
        sa.UniqueConstraint("alias_slug", name="uq_ingress_alias_slug"),
        schema="vc",
    )
    op.create_index("ix_ingress_alias_vault", "ingress_alias", ["vault_id"], schema="vc")

    # vc.artifact — spec §7.1
    # Note: access_group_id column exists but FK constraint is deferred to Phase D
    # (vc.access_group does not exist yet). See SPEC_DRIFT_LOG.
    op.create_table(
        "artifact",
        sa.Column("artifact_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("vault_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("partition_id", PGUUID(as_uuid=True), nullable=True),
        sa.Column("access_group_id", PGUUID(as_uuid=True), nullable=True),  # FK added Phase D
        sa.Column("ingress_channel", ingress_channel, nullable=False),
        sa.Column("ingress_context", sa.Text, nullable=True),
        sa.Column("assigned_context", sa.Text, nullable=True),
        sa.Column("artifact_status", artifact_status, nullable=False, server_default="QUARANTINED"),
        sa.Column("quarantine_reason", sa.Text, nullable=True),
        sa.Column("original_filename", sa.Text, nullable=False),
        sa.Column("mime_type", sa.Text, nullable=False),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("sha256_hash", sa.Text, nullable=False),
        sa.Column("s3_key", sa.Text, nullable=False),
        sa.Column("uploader_audit_actor_id", PGUUID(as_uuid=True), nullable=True),
        sa.Column("sender_address", sa.Text, nullable=True),
        sa.Column("parent_artifact_id", PGUUID(as_uuid=True), nullable=True),
        sa.Column("source_vault_id", PGUUID(as_uuid=True), nullable=True),
        sa.Column("source_artifact_id", PGUUID(as_uuid=True), nullable=True),
        sa.Column("tags", ARRAY(sa.Text), nullable=False, server_default=sa.text("ARRAY[]::text[]")),
        sa.Column("received_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("activated_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("consumer_metadata", JSONB, nullable=True),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vc.vault.vault_id"], ondelete="RESTRICT", name="fk_artifact_vault",
        ),
        sa.ForeignKeyConstraint(
            ["partition_id"],
            ["vc.vault_partition.partition_id"],
            ondelete="RESTRICT",
            name="fk_artifact_partition",
        ),
        sa.ForeignKeyConstraint(
            ["parent_artifact_id"],
            ["vc.artifact.artifact_id"],
            ondelete="SET NULL",
            name="fk_artifact_parent",
        ),
        sa.ForeignKeyConstraint(
            ["source_vault_id"], ["vc.vault.vault_id"], ondelete="SET NULL", name="fk_artifact_source_vault",
        ),
        sa.ForeignKeyConstraint(
            ["source_artifact_id"],
            ["vc.artifact.artifact_id"],
            ondelete="SET NULL",
            name="fk_artifact_source_artifact",
        ),
        schema="vc",
    )
    op.create_index("ix_artifact_vault_received", "artifact", ["vault_id", "received_at"], schema="vc")
    op.create_index("ix_artifact_vault_status", "artifact", ["vault_id", "artifact_status"], schema="vc")
    op.create_index("ix_artifact_tags", "artifact", ["tags"], postgresql_using="gin", schema="vc")

    # vc.trusted_sender_whitelist — spec §16
    op.create_table(
        "trusted_sender_whitelist",
        sa.Column("whitelist_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("vault_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("sender_pattern", sa.Text, nullable=False),
        sa.Column("added_by", PGUUID(as_uuid=True), nullable=False),
        sa.Column("added_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vc.vault.vault_id"], ondelete="CASCADE", name="fk_trusted_sender_vault",
        ),
        sa.UniqueConstraint("vault_id", "sender_pattern", name="uq_trusted_sender_per_vault"),
        schema="vc",
    )
    op.create_index("ix_trusted_sender_vault", "trusted_sender_whitelist", ["vault_id"], schema="vc")


def downgrade() -> None:
    op.drop_index("ix_trusted_sender_vault", table_name="trusted_sender_whitelist", schema="vc")
    op.drop_table("trusted_sender_whitelist", schema="vc")
    op.drop_index("ix_artifact_tags", table_name="artifact", schema="vc")
    op.drop_index("ix_artifact_vault_status", table_name="artifact", schema="vc")
    op.drop_index("ix_artifact_vault_received", table_name="artifact", schema="vc")
    op.drop_table("artifact", schema="vc")
    op.drop_index("ix_ingress_alias_vault", table_name="ingress_alias", schema="vc")
    op.drop_table("ingress_alias", schema="vc")
    op.execute("DROP TYPE vc.artifact_status_enum")
    op.execute("DROP TYPE vc.ingress_channel_enum")
    op.execute("DROP TYPE vc.alias_status_enum")
