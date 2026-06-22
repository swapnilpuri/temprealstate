"""Access group template CRUD, clone, two-tier isolation, and vault sync (spec §10.3-§10.6).

Isolation (spec §10.5): a CONSUMER template is only visible/usable to its owner_app_id. PLATFORM
templates are visible to everyone but only vault:template-admin can create/modify them.
"""

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import JWTClaims
from app.db.models.access_group import (
    AccessGroup,
    AccessGroupMembership,
    AccessGroupTemplate,
    AccessGroupTemplateGroup,
    AccessGroupTemplateMembership,
)
from app.db.models.vault import Vault, VaultAuditLog, VaultStatus


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": {"code": code, "message": message, "details": None}},
    )


class TemplateService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    async def create_template(
        self,
        template_name: str,
        groups: list[dict],
        claims: JWTClaims,
    ) -> AccessGroupTemplate:
        """Creates a CONSUMER template owned by the caller's app, unless the caller holds
        vault:template-admin — in which case a PLATFORM template is created (spec §10.3, §10.5).
        """
        scope = "PLATFORM" if "vault:template-admin" in claims.scopes else "CONSUMER"
        now = datetime.now(UTC)

        template = AccessGroupTemplate(
            template_name=template_name,
            template_scope=scope,
            owner_app_id=None if scope == "PLATFORM" else claims.app_id,
            created_by=claims.audit_actor_id,
            created_at=now,
            is_active=True,
        )
        self._session.add(template)
        await self._session.flush()

        for group_spec in groups:
            await self._add_template_group(template.template_id, group_spec)

        await self._record_audit_no_vault("TEMPLATE_CREATED", template.template_id, claims)
        await self._session.commit()
        return template

    async def get_template(self, template_id: uuid.UUID, claims: JWTClaims) -> AccessGroupTemplate:
        template = await self._session.get(AccessGroupTemplate, template_id)
        if template is None:
            raise _error(404, "TEMPLATE_NOT_FOUND", "Template not found")
        self._check_accessible(template, claims)
        return template

    async def list_templates(self, claims: JWTClaims) -> list[AccessGroupTemplate]:
        rows = await self._session.scalars(
            select(AccessGroupTemplate).where(
                or_(
                    AccessGroupTemplate.template_scope == "PLATFORM",
                    AccessGroupTemplate.owner_app_id == claims.app_id,
                )
            )
        )
        return list(rows)

    async def clone_template(
        self, source_template_id: uuid.UUID, new_name: str, claims: JWTClaims,
    ) -> AccessGroupTemplate:
        """spec §10.5 — clone is fully independent; changes to the source don't propagate."""
        source = await self._session.get(AccessGroupTemplate, source_template_id)
        if source is None:
            raise _error(404, "TEMPLATE_NOT_FOUND", "Source template not found")
        self._check_accessible(source, claims)

        source_groups = list(await self._session.scalars(
            select(AccessGroupTemplateGroup).where(AccessGroupTemplateGroup.template_id == source_template_id)
        ))

        now = datetime.now(UTC)
        clone = AccessGroupTemplate(
            template_name=new_name,
            template_scope="CONSUMER",
            owner_app_id=claims.app_id,
            cloned_from_template_id=source_template_id,
            created_by=claims.audit_actor_id,
            created_at=now,
            is_active=True,
        )
        self._session.add(clone)
        await self._session.flush()

        for source_group in source_groups:
            source_memberships = list(await self._session.scalars(
                select(AccessGroupTemplateMembership).where(
                    AccessGroupTemplateMembership.group_id == source_group.group_id
                )
            ))
            await self._add_template_group(clone.template_id, {
                "group_name": source_group.group_name,
                "sort_order": source_group.sort_order,
                "memberships": [
                    {"role_label": m.role_label, "access_level": m.access_level} for m in source_memberships
                ],
            })

        await self._record_audit_no_vault("TEMPLATE_CLONED", clone.template_id, claims, {
            "cloned_from_template_id": str(source_template_id),
        })
        await self._session.commit()
        return clone

    async def patch_membership(
        self,
        template_id: uuid.UUID,
        membership_id: uuid.UUID,
        access_level: str,
        claims: JWTClaims,
    ) -> AccessGroupTemplateMembership:
        template = await self._session.get(AccessGroupTemplate, template_id)
        if template is None:
            raise _error(404, "TEMPLATE_NOT_FOUND", "Template not found")
        self._check_modifiable(template, claims)

        membership = await self._session.scalar(
            select(AccessGroupTemplateMembership).where(
                AccessGroupTemplateMembership.membership_id == membership_id
            )
        )
        if membership is None or membership.group_id not in {
            g.group_id for g in await self._session.scalars(
                select(AccessGroupTemplateGroup).where(AccessGroupTemplateGroup.template_id == template_id)
            )
        }:
            raise _error(404, "TEMPLATE_MEMBERSHIP_NOT_FOUND", "Membership not found on this template")

        membership.access_level = access_level
        await self._session.commit()
        return membership

    async def deactivate_template(self, template_id: uuid.UUID, claims: JWTClaims) -> None:
        """spec §10.6 — deactivate (is_active=false). Cannot delete (or deactivate) platform
        templates through this endpoint."""
        template = await self._session.get(AccessGroupTemplate, template_id)
        if template is None:
            raise _error(404, "TEMPLATE_NOT_FOUND", "Template not found")
        if template.template_scope == "PLATFORM":
            raise _error(403, "PLATFORM_TEMPLATE_PROTECTED", "Platform templates cannot be deactivated via this endpoint")
        self._check_modifiable(template, claims)

        template.is_active = False
        await self._record_audit_no_vault("TEMPLATE_DEACTIVATED", template_id, claims)
        await self._session.commit()

    # ------------------------------------------------------------------
    # Materialisation — used by vault creation and the sync endpoint
    # ------------------------------------------------------------------

    async def materialize_template_to_vault(
        self, vault_id: uuid.UUID, template_id: uuid.UUID, claims: JWTClaims,
    ) -> list[AccessGroup]:
        """Copies template_group/template_membership rows into vc.access_group/membership for
        this vault. Materialised copies are independent of the template (spec §10.5 Non-retroactive)."""
        template_groups = list(await self._session.scalars(
            select(AccessGroupTemplateGroup).where(AccessGroupTemplateGroup.template_id == template_id)
        ))

        created_groups: list[AccessGroup] = []
        now = datetime.now(UTC)
        for tg in template_groups:
            existing = await self._session.scalar(
                select(AccessGroup).where(AccessGroup.vault_id == vault_id, AccessGroup.group_name == tg.group_name)
            )
            if existing is not None:
                group = existing
                group.source_template_id = template_id
                group.template_sync_status = "SYNCED"
            else:
                group = AccessGroup(
                    vault_id=vault_id,
                    group_name=tg.group_name,
                    source_template_id=template_id,
                    template_sync_status="SYNCED",
                    created_by=claims.audit_actor_id,
                    created_at=now,
                )
                self._session.add(group)
                await self._session.flush()

            template_memberships = list(await self._session.scalars(
                select(AccessGroupTemplateMembership).where(AccessGroupTemplateMembership.group_id == tg.group_id)
            ))
            for tm in template_memberships:
                membership = await self._session.scalar(
                    select(AccessGroupMembership).where(
                        AccessGroupMembership.group_id == group.group_id,
                        AccessGroupMembership.role_label == tm.role_label,
                    )
                )
                if membership is None:
                    self._session.add(AccessGroupMembership(
                        group_id=group.group_id, role_label=tm.role_label, access_level=tm.access_level,
                    ))
                else:
                    membership.access_level = tm.access_level

            created_groups.append(group)

        return created_groups

    async def sync_template(self, vault: Vault, template_id: uuid.UUID, claims: JWTClaims) -> list[AccessGroup]:
        """PATCH /v1/vaults/{id}/access-groups/sync-template (spec §10.5)."""
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")

        template = await self._session.get(AccessGroupTemplate, template_id)
        if template is None:
            raise _error(404, "TEMPLATE_NOT_FOUND", "Template not found")
        self._check_accessible(template, claims)

        groups = await self.materialize_template_to_vault(vault.vault_id, template_id, claims)

        now = datetime.now(UTC)
        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ACCESS_GROUP_TEMPLATE_SYNCED",
            event_data={"template_id": str(template_id)},
            occurred_at=now,
        ))
        await self._session.commit()
        return groups

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _add_template_group(self, template_id: uuid.UUID, group_spec: dict) -> None:
        group = AccessGroupTemplateGroup(
            template_id=template_id,
            group_name=group_spec["group_name"],
            sort_order=group_spec.get("sort_order", 0),
        )
        self._session.add(group)
        await self._session.flush()
        for m in group_spec.get("memberships", []):
            self._session.add(AccessGroupTemplateMembership(
                group_id=group.group_id, role_label=m["role_label"], access_level=m["access_level"],
            ))

    def _check_accessible(self, template: AccessGroupTemplate, claims: JWTClaims) -> None:
        """spec §10.5 — CONSUMER templates are only visible to their owning app."""
        if template.template_scope == "CONSUMER" and template.owner_app_id != claims.app_id:
            raise _error(403, "TEMPLATE_NOT_ACCESSIBLE", "This template belongs to another consumer app")

    def _check_modifiable(self, template: AccessGroupTemplate, claims: JWTClaims) -> None:
        if template.template_scope == "PLATFORM" and "vault:template-admin" not in claims.scopes:
            raise _error(403, "INSUFFICIENT_SCOPE", "vault:template-admin required to modify a PLATFORM template")
        if template.template_scope == "CONSUMER" and template.owner_app_id != claims.app_id:
            raise _error(403, "TEMPLATE_NOT_ACCESSIBLE", "This template belongs to another consumer app")

    async def _record_audit_no_vault(
        self, event_type: str, template_id: uuid.UUID, claims: JWTClaims, extra: dict | None = None,
    ) -> None:
        """Template events have no owning vault (templates are platform/consumer-app-scoped, not
        vault-scoped) — vault_id is NULL. See SPEC_DRIFT_LOG.md for why vault_id had to become
        nullable on vc.vault_audit_log to make this representable at all."""
        event_data = {"template_id": str(template_id)}
        if extra:
            event_data.update(extra)
        self._session.add(VaultAuditLog(
            vault_id=None,
            audit_actor_id=claims.audit_actor_id,
            event_type=event_type,
            event_data=event_data,
            occurred_at=datetime.now(UTC),
        ))
