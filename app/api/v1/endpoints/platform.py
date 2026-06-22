"""Management Portal platform:read endpoints (spec §18.2). Never reachable by consumer apps —
GateKeeper never issues platform:read to a consumer-app credential (Principle 07).

GET /v1/vaults          — platform:read — cross-vault list
GET /v1/vaults/metrics  — platform:read — aggregate metrics
GET /v1/users           — platform:read — pseudonymous user registry
"""

import uuid

from fastapi import APIRouter, Depends

from app.api.v1.schemas.platform import (
    PlatformMetricsResponse,
    PlatformUserSummary,
    PlatformVaultListResponse,
    PlatformVaultSummary,
)
from app.core.deps import require_scope
from app.db.session import get_session
from app.services.platform import PlatformService
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(tags=["platform"])


@router.get("/vaults", response_model=PlatformVaultListResponse, dependencies=[Depends(require_scope("platform:read"))])
async def list_all_vaults(
    limit: int = 50,
    cursor: uuid.UUID | None = None,
    session: AsyncSession = Depends(get_session),
):
    service = PlatformService(session)
    vaults, next_cursor = await service.list_vaults(limit, cursor)
    return PlatformVaultListResponse(
        items=[
            PlatformVaultSummary(
                vault_id=v.vault_id,
                owner_user_id=v.owner_user_id,
                email_slug=v.email_slug,
                vault_status=v.vault_status,
                storage_bytes=v.storage_bytes,
                created_at=v.created_at,
            )
            for v in vaults
        ],
        next_cursor=next_cursor,
    )


@router.get("/vaults/metrics", response_model=PlatformMetricsResponse, dependencies=[Depends(require_scope("platform:read"))])
async def vault_metrics(session: AsyncSession = Depends(get_session)):
    service = PlatformService(session)
    return PlatformMetricsResponse(**await service.metrics())


@router.get("/users", response_model=list[PlatformUserSummary], dependencies=[Depends(require_scope("platform:read"))])
async def list_users(session: AsyncSession = Depends(get_session)):
    service = PlatformService(session)
    return [PlatformUserSummary(**u) for u in await service.list_users()]
