"""Access group template endpoints (spec §10.4-§10.6, §18.2).

POST   /v1/access-group-templates                          — vault:admin (or vault:template-admin for PLATFORM)
POST   /v1/access-group-templates/clone                     — vault:admin
GET    /v1/access-group-templates                           — vault:read
GET    /v1/access-group-templates/{id}                      — vault:read
PATCH  /v1/access-group-templates/{id}/memberships/{id}     — vault:admin
DELETE /v1/access-group-templates/{id}                      — vault:admin
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas.template import CloneTemplateRequest, CreateTemplateRequest, PatchTemplateMembershipRequest, TemplateResponse
from app.core.auth import JWTClaims
from app.core.deps import require_scope
from app.db.session import get_session
from app.services.template import TemplateService

router = APIRouter(tags=["access-group-templates"])


def _to_response(t) -> TemplateResponse:
    return TemplateResponse(
        template_id=t.template_id,
        template_name=t.template_name,
        template_scope=t.template_scope,
        owner_app_id=t.owner_app_id,
        cloned_from_template_id=t.cloned_from_template_id,
        is_active=t.is_active,
        created_at=t.created_at,
    )


@router.post("/access-group-templates", response_model=TemplateResponse, status_code=201)
async def create_template(
    body: CreateTemplateRequest,
    claims: Annotated[JWTClaims, Depends(require_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
):
    service = TemplateService(session)
    template = await service.create_template(
        body.template_name, [g.model_dump() for g in body.groups], claims,
    )
    return _to_response(template)


@router.post("/access-group-templates/clone", response_model=TemplateResponse, status_code=201)
async def clone_template(
    body: CloneTemplateRequest,
    claims: Annotated[JWTClaims, Depends(require_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
):
    service = TemplateService(session)
    clone = await service.clone_template(body.source_template_id, body.new_name, claims)
    return _to_response(clone)


@router.get("/access-group-templates", response_model=list[TemplateResponse])
async def list_templates(
    claims: Annotated[JWTClaims, Depends(require_scope("vault:read"))],
    session: AsyncSession = Depends(get_session),
):
    service = TemplateService(session)
    templates = await service.list_templates(claims)
    return [_to_response(t) for t in templates]


@router.get("/access-group-templates/{template_id}", response_model=TemplateResponse)
async def get_template(
    template_id: uuid.UUID,
    claims: Annotated[JWTClaims, Depends(require_scope("vault:read"))],
    session: AsyncSession = Depends(get_session),
):
    service = TemplateService(session)
    template = await service.get_template(template_id, claims)
    return _to_response(template)


@router.patch("/access-group-templates/{template_id}/memberships/{membership_id}")
async def patch_template_membership(
    template_id: uuid.UUID,
    membership_id: uuid.UUID,
    body: PatchTemplateMembershipRequest,
    claims: Annotated[JWTClaims, Depends(require_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
):
    service = TemplateService(session)
    membership = await service.patch_membership(template_id, membership_id, body.access_level, claims)
    return {
        "membership_id": membership.membership_id,
        "group_id": membership.group_id,
        "role_label": membership.role_label,
        "access_level": membership.access_level,
    }


@router.delete("/access-group-templates/{template_id}", status_code=204)
async def deactivate_template(
    template_id: uuid.UUID,
    claims: Annotated[JWTClaims, Depends(require_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
):
    service = TemplateService(session)
    await service.deactivate_template(template_id, claims)
