"""Phase A — vault identity tables.

Revision ID: 0001
Revises:
Create Date: 2026-06-21

Creates:
  vc.vault                  spec §3.1
  vc.vault_status_history   spec §3.5
  vc.vault_subscriptions    spec §4.3
  vc.vault_partition        spec §9.1  (created here because vault creation atomically inserts the
                                        root partition at step 8 of the vault creation transaction;
                                        full partition CRUD API is Phase D — see SPEC_DRIFT_LOG)
  vc.vault_audit_log        spec §14.1 (created here because vault creation writes two audit rows
                                        atomically at steps 9–10; all 34 event types wired in
                                        Phase E — see SPEC_DRIFT_LOG)
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ENUM as PGENUM
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # PostgreSQL native enum types in the vc schema, created explicitly (not via
    # op.create_table's column type) so they exist exactly once even though they're reused
    # across multiple tables below.
    #
    # NOTE: column type objects below use postgresql.ENUM (PGENUM), not generic sa.Enum, even
    # though both accept create_type=False. With op.create_table()'s checkfirst=False, generic
    # sa.Enum's create_type=False is NOT honored on SQLAlchemy 2.0.51 — it re-issues CREATE TYPE
    # on the first table that references the enum and crashes with DuplicateObject. Confirmed via
    # a minimal reproduction outside Alembic entirely. postgresql.ENUM does honor the flag
    # correctly. See docs/SPEC_DRIFT_LOG.md.
    op.execute("CREATE TYPE vc.vault_status_enum AS ENUM ('OPERATIONAL', 'SEALED')")
    op.execute("CREATE TYPE vc.subscription_status_enum AS ENUM ('ACTIVE', 'INACTIVE', 'REVOKED')")

    vault_status = PGENUM(
        "OPERATIONAL", "SEALED",
        name="vault_status_enum", schema="vc", create_type=False,
    )
    subscription_status = PGENUM(
        "ACTIVE", "INACTIVE", "REVOKED",
        name="subscription_status_enum", schema="vc", create_type=False,
    )

    # vc.vault — spec §3.1
    op.create_table(
        "vault",
        sa.Column("vault_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("owner_user_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("anchor_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("email_slug", sa.Text, nullable=False),
        sa.Column("url_slug", sa.Text, nullable=False),
        sa.Column("vault_status", vault_status, nullable=False, server_default="OPERATIONAL"),
        sa.Column("storage_bytes", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("last_activity_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("consumer_metadata", JSONB, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("sealed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("restored_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("restored_by", sa.Text, nullable=True),
        sa.Column("restored_reason", sa.Text, nullable=True),
        sa.UniqueConstraint("owner_user_id", "anchor_id", name="uq_vault_owner_anchor"),
        sa.UniqueConstraint("email_slug", name="uq_vault_email_slug"),
        sa.UniqueConstraint("url_slug", name="uq_vault_url_slug"),
        sa.CheckConstraint("storage_bytes >= 0", name="ck_vault_storage_bytes_nonneg"),
        schema="vc",
    )

    # vc.vault_status_history — spec §3.5
    op.create_table(
        "vault_status_history",
        sa.Column("history_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("vault_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("from_status", vault_status, nullable=True),
        sa.Column("to_status", vault_status, nullable=False),
        sa.Column("triggered_by_audit_actor_id", PGUUID(as_uuid=True), nullable=True),
        sa.Column("triggered_by_event", sa.Text, nullable=True),
        sa.Column("reason_code", sa.Text, nullable=True),
        sa.Column("transitioned_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vc.vault.vault_id"], ondelete="RESTRICT", name="fk_vault_status_history_vault",
        ),
        schema="vc",
    )

    # vc.vault_subscriptions — spec §4.3
    op.create_table(
        "vault_subscriptions",
        sa.Column("id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("vault_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("subscription_id", sa.Text, nullable=False),
        sa.Column("authorized_by", PGUUID(as_uuid=True), nullable=False),
        sa.Column("authorized_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("status", subscription_status, nullable=False, server_default="ACTIVE"),
        sa.Column("status_changed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("manifest_signature", sa.Text, nullable=True),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vc.vault.vault_id"], ondelete="CASCADE", name="fk_vault_subscriptions_vault",
        ),
        sa.UniqueConstraint("vault_id", "subscription_id", name="uq_vault_subscription"),
        schema="vc",
    )

    # vc.vault_partition — spec §9.1 (Phase A minimal: root partition at vault creation step 8)
    op.create_table(
        "vault_partition",
        sa.Column("partition_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("vault_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("partition_name", sa.Text, nullable=False),
        sa.Column("parent_partition_id", PGUUID(as_uuid=True), nullable=True),
        sa.Column("is_root", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_by", PGUUID(as_uuid=True), nullable=False),
        sa.Column("consumer_metadata", JSONB, nullable=True),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vc.vault.vault_id"], ondelete="CASCADE", name="fk_vault_partition_vault",
        ),
        sa.ForeignKeyConstraint(
            ["parent_partition_id"],
            ["vc.vault_partition.partition_id"],
            ondelete="RESTRICT",
            name="fk_vault_partition_parent",
        ),
        sa.UniqueConstraint("vault_id", "partition_name", name="uq_partition_name_per_vault"),
        schema="vc",
    )

    # vc.vault_audit_log — spec §14.1 (Phase A wires VAULT_CREATED + SUBSCRIPTION_AUTHORIZED)
    op.create_table(
        "vault_audit_log",
        sa.Column("log_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("vault_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("audit_actor_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.Text, nullable=False),
        sa.Column("artifact_id", PGUUID(as_uuid=True), nullable=True),
        sa.Column("event_data", JSONB, nullable=False, server_default=sa.text("'{}'")),
        sa.Column("occurred_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vc.vault.vault_id"], ondelete="RESTRICT", name="fk_vault_audit_log_vault",
        ),
        schema="vc",
    )
    op.create_index(
        "ix_vault_audit_log_vault_occurred",
        "vault_audit_log",
        ["vault_id", "occurred_at"],
        schema="vc",
    )


def downgrade() -> None:
    op.drop_index("ix_vault_audit_log_vault_occurred", table_name="vault_audit_log", schema="vc")
    op.drop_table("vault_audit_log", schema="vc")
    op.drop_table("vault_partition", schema="vc")
    op.drop_table("vault_subscriptions", schema="vc")
    op.drop_table("vault_status_history", schema="vc")
    op.drop_table("vault", schema="vc")
    op.execute("DROP TYPE vc.subscription_status_enum")
    op.execute("DROP TYPE vc.vault_status_enum")
