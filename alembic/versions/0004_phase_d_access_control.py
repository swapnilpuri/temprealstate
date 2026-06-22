"""Phase D — storage telemetry, access control, templates, named grants.

Revision ID: 0004
Revises: 0003
Create Date: 2026-06-21

Creates:
  vc.access_group                      spec §10.1 (drift — see SPEC_DRIFT_LOG.md)
  vc.access_group_membership           spec §10.2
  vc.access_group_template             spec §10.4
  vc.access_group_template_group       spec §10.4
  vc.access_group_template_membership  spec §10.4
  vc.named_user_grant                  spec §17
  vc.artifact_storage_event            spec §11.1

Alters:
  vc.artifact.access_group_id — adds FK to vc.access_group (deferred from Phase B, see
  SPEC_DRIFT_LOG.md drift entry "artifact.access_group_id FK deferred to Phase D")
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ENUM as PGENUM
from sqlalchemy.dialects.postgresql import UUID as PGUUID

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TYPE vc.access_level_enum AS ENUM ('FULL', 'CONFIGURABLE', 'NONE')")
    op.execute("CREATE TYPE vc.template_scope_enum AS ENUM ('PLATFORM', 'CONSUMER')")
    op.execute(
        "CREATE TYPE vc.storage_event_type_enum AS ENUM ('UPLOAD', 'SOFT_DELETE', 'QUARANTINE_REJECT')"
    )

    # postgresql.ENUM (PGENUM), not generic sa.Enum — see 0001's upgrade() docstring note.
    access_level = PGENUM("FULL", "CONFIGURABLE", "NONE", name="access_level_enum", schema="vc", create_type=False)
    template_scope = PGENUM("PLATFORM", "CONSUMER", name="template_scope_enum", schema="vc", create_type=False)
    storage_event_type = PGENUM(
        "UPLOAD", "SOFT_DELETE", "QUARANTINE_REJECT",
        name="storage_event_type_enum", schema="vc", create_type=False,
    )

    # vc.access_group_template — spec §10.4 (created before access_group, which references it)
    op.create_table(
        "access_group_template",
        sa.Column("template_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("template_name", sa.Text, nullable=False),
        sa.Column("template_scope", template_scope, nullable=False),
        sa.Column("owner_app_id", PGUUID(as_uuid=True), nullable=True),
        sa.Column("cloned_from_template_id", PGUUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_by", PGUUID(as_uuid=True), nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.ForeignKeyConstraint(
            ["cloned_from_template_id"], ["vc.access_group_template.template_id"],
            ondelete="SET NULL", name="fk_template_cloned_from",
        ),
        schema="vc",
    )

    # vc.access_group_template_group — spec §10.4
    op.create_table(
        "access_group_template_group",
        sa.Column("group_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("template_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("group_name", sa.Text, nullable=False),
        sa.Column("sort_order", sa.Integer, nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(
            ["template_id"], ["vc.access_group_template.template_id"],
            ondelete="CASCADE", name="fk_template_group_template",
        ),
        schema="vc",
    )

    # vc.access_group_template_membership — spec §10.4
    op.create_table(
        "access_group_template_membership",
        sa.Column("membership_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("group_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("role_label", sa.Text, nullable=False),
        sa.Column("access_level", access_level, nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"], ["vc.access_group_template_group.group_id"],
            ondelete="CASCADE", name="fk_template_membership_group",
        ),
        schema="vc",
    )

    # vc.access_group — spec §10.1, drift-logged (no formal table given in spec)
    op.create_table(
        "access_group",
        sa.Column("group_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("vault_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("group_name", sa.Text, nullable=False),
        sa.Column("source_template_id", PGUUID(as_uuid=True), nullable=True),
        sa.Column("template_sync_status", sa.Text, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_by", PGUUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vc.vault.vault_id"], ondelete="CASCADE", name="fk_access_group_vault",
        ),
        sa.ForeignKeyConstraint(
            ["source_template_id"], ["vc.access_group_template.template_id"],
            ondelete="SET NULL", name="fk_access_group_source_template",
        ),
        sa.UniqueConstraint("vault_id", "group_name", name="uq_access_group_name_per_vault"),
        schema="vc",
    )

    # vc.access_group_membership — spec §10.2
    op.create_table(
        "access_group_membership",
        sa.Column("membership_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("group_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("role_label", sa.Text, nullable=False),
        sa.Column("access_level", access_level, nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"], ["vc.access_group.group_id"], ondelete="CASCADE", name="fk_access_group_membership_group",
        ),
        sa.UniqueConstraint("group_id", "role_label", name="uq_access_group_membership_role"),
        schema="vc",
    )

    # vc.named_user_grant — spec §17
    op.create_table(
        "named_user_grant",
        sa.Column("grant_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("artifact_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("vault_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("grantee_audit_actor_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("access_level", access_level, nullable=False),
        sa.Column("granted_by", PGUUID(as_uuid=True), nullable=False),
        sa.Column("granted_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("revoked_by", PGUUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["vc.artifact.artifact_id"], ondelete="CASCADE", name="fk_named_grant_artifact",
        ),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vc.vault.vault_id"], ondelete="RESTRICT", name="fk_named_grant_vault",
        ),
        schema="vc",
    )
    op.create_index("ix_named_user_grant_artifact", "named_user_grant", ["artifact_id"], schema="vc")
    op.create_index("ix_named_user_grant_grantee", "named_user_grant", ["grantee_audit_actor_id"], schema="vc")

    # vc.artifact_storage_event — spec §11.1
    op.create_table(
        "artifact_storage_event",
        sa.Column("event_id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("vault_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("artifact_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("bytes_delta", sa.BigInteger, nullable=False),
        sa.Column("event_type", storage_event_type, nullable=False),
        sa.Column("occurred_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vc.vault.vault_id"], ondelete="RESTRICT", name="fk_storage_event_vault",
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["vc.artifact.artifact_id"], ondelete="RESTRICT", name="fk_storage_event_artifact",
        ),
        schema="vc",
    )
    op.create_index("ix_artifact_storage_event_vault", "artifact_storage_event", ["vault_id"], schema="vc")
    op.create_index("ix_artifact_storage_event_artifact", "artifact_storage_event", ["artifact_id"], schema="vc")

    # Deferred FK from Phase B (spec §7.1 drift entry)
    op.create_foreign_key(
        "fk_artifact_access_group", "artifact", "access_group",
        ["access_group_id"], ["group_id"],
        source_schema="vc", referent_schema="vc", ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_artifact_access_group", "artifact", schema="vc", type_="foreignkey")

    op.drop_index("ix_artifact_storage_event_artifact", table_name="artifact_storage_event", schema="vc")
    op.drop_index("ix_artifact_storage_event_vault", table_name="artifact_storage_event", schema="vc")
    op.drop_table("artifact_storage_event", schema="vc")

    op.drop_index("ix_named_user_grant_grantee", table_name="named_user_grant", schema="vc")
    op.drop_index("ix_named_user_grant_artifact", table_name="named_user_grant", schema="vc")
    op.drop_table("named_user_grant", schema="vc")

    op.drop_table("access_group_membership", schema="vc")
    op.drop_table("access_group", schema="vc")
    op.drop_table("access_group_template_membership", schema="vc")
    op.drop_table("access_group_template_group", schema="vc")
    op.drop_table("access_group_template", schema="vc")

    op.execute("DROP TYPE vc.storage_event_type_enum")
    op.execute("DROP TYPE vc.template_scope_enum")
    op.execute("DROP TYPE vc.access_level_enum")
