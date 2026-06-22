"""Phase D SQLAlchemy models: vc.access_group, vc.access_group_membership,
vc.access_group_template, vc.access_group_template_group, vc.access_group_template_membership.

Spec drift note (see docs/SPEC_DRIFT_LOG.md): the spec (§10.1, §10.2, §2.2) describes
vc.access_group and vc.access_group_membership in prose and via the FK map, but gives no formal
column table for them (unlike the three template tables in §10.4, which are given verbatim).
The shape below mirrors access_group_template/access_group_template_membership exactly, since
vault-level access groups are "materialised copies" of template groups (spec §10.5).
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

_access_level_pg = sa.Enum(
    "FULL", "CONFIGURABLE", "NONE",
    name="access_level_enum", schema=SCHEMA, create_type=False,
)
_template_scope_pg = sa.Enum(
    "PLATFORM", "CONSUMER",
    name="template_scope_enum", schema=SCHEMA, create_type=False,
)


class AccessLevel(str, enum.Enum):
    FULL = "FULL"
    CONFIGURABLE = "CONFIGURABLE"
    NONE = "NONE"


class TemplateScope(str, enum.Enum):
    PLATFORM = "PLATFORM"
    CONSUMER = "CONSUMER"


class AccessGroup(Base):
    """Vault-level access group (spec §10.1). See module docstring re: spec drift."""
    __tablename__ = "access_group"
    __table_args__ = (
        sa.UniqueConstraint("vault_id", "group_name", name="uq_access_group_name_per_vault"),
        {"schema": SCHEMA},
    )

    group_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vault_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vc.vault.vault_id", ondelete="CASCADE"), nullable=False,
    )
    group_name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    # Informational only — materialised groups are independent of their source (spec §10.5
    # "Non-retroactive"). Used by the sync-template endpoint to know what to re-apply.
    source_template_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.access_group_template.template_id", ondelete="SET NULL"),
        nullable=True,
    )
    # NULL for groups with no source_template_id. "SYNCED" right after creation/sync from a
    # template, "DRIFTED" once a local edit diverges from that template (spec §10.5).
    template_sync_status: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )
    created_by: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)


class AccessGroupMembership(Base):
    """role_label -> access_level mapping within a vault-level group (spec §10.2 step 2)."""
    __tablename__ = "access_group_membership"
    __table_args__ = (
        sa.UniqueConstraint("group_id", "role_label", name="uq_access_group_membership_role"),
        {"schema": SCHEMA},
    )

    membership_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vc.access_group.group_id", ondelete="CASCADE"), nullable=False,
    )
    role_label: Mapped[str] = mapped_column(sa.Text, nullable=False)
    access_level: Mapped[str] = mapped_column(_access_level_pg, nullable=False)


class AccessGroupTemplate(Base):
    """spec §10.4."""
    __tablename__ = "access_group_template"
    __table_args__ = {"schema": SCHEMA}

    template_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    template_name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    template_scope: Mapped[str] = mapped_column(_template_scope_pg, nullable=False)
    owner_app_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    cloned_from_template_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.access_group_template.template_id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"),
    )
    created_by: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    is_active: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)


class AccessGroupTemplateGroup(Base):
    """spec §10.4."""
    __tablename__ = "access_group_template_group"
    __table_args__ = {"schema": SCHEMA}

    group_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    template_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vc.access_group_template.template_id", ondelete="CASCADE"), nullable=False,
    )
    group_name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    sort_order: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)


class AccessGroupTemplateMembership(Base):
    """spec §10.4."""
    __tablename__ = "access_group_template_membership"
    __table_args__ = {"schema": SCHEMA}

    membership_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vc.access_group_template_group.group_id", ondelete="CASCADE"),
        nullable=False,
    )
    role_label: Mapped[str] = mapped_column(sa.Text, nullable=False)
    access_level: Mapped[str] = mapped_column(_access_level_pg, nullable=False)
