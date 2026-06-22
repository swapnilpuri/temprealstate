"""Tests for vault partition CRUD (spec §9).

Critical spec assertions verified:
  - Root partition is never deletable (spec §9.1 deletion guard)
  - A partition with artifacts assigned cannot be deleted (spec §9.1 deletion guard)
"""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.core.auth import JWTClaims
from app.db.models.vault import Vault, VaultPartition
from app.services.partition import PartitionService

_VAULT_ID = uuid.UUID("00000000-0000-0000-0005-000000000001")
_ACTOR_ID = uuid.UUID("00000000-0000-0000-0005-000000000002")
_APP_ID = uuid.UUID("00000000-0000-0000-0005-000000000003")


def _make_claims():
    return JWTClaims(audit_actor_id=_ACTOR_ID, app_id=_APP_ID, subscription_id="sub-1", scopes={"vault:admin"}, raw={})


def _make_vault(status="OPERATIONAL"):
    v = Vault()
    v.vault_id = _VAULT_ID
    v.vault_status = status
    v.storage_bytes = 0
    return v


def _make_partition(is_root=False):
    p = MagicMock(spec=VaultPartition)
    p.partition_id = uuid.uuid4()
    p.vault_id = _VAULT_ID
    p.partition_name = "root" if is_root else "Inspections"
    p.parent_partition_id = None
    p.is_root = is_root
    p.created_at = datetime.now(UTC)
    p.consumer_metadata = None
    return p


@pytest.mark.anyio
async def test_root_partition_cannot_be_deleted():
    root = _make_partition(is_root=True)
    session = AsyncMock()
    session.scalar = AsyncMock(return_value=root)
    service = PartitionService(session)

    with pytest.raises(HTTPException) as exc_info:
        await service.delete_partition(_make_vault(), root.partition_id, _make_claims())

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["error"]["code"] == "ROOT_PARTITION_NOT_DELETABLE"


@pytest.mark.anyio
async def test_partition_with_artifacts_cannot_be_deleted():
    partition = _make_partition(is_root=False)
    session = AsyncMock()
    # First scalar() call returns the partition; second (artifact existence check) returns a hit.
    session.scalar = AsyncMock(side_effect=[partition, uuid.uuid4()])
    service = PartitionService(session)

    with pytest.raises(HTTPException) as exc_info:
        await service.delete_partition(_make_vault(), partition.partition_id, _make_claims())

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["error"]["code"] == "PARTITION_NOT_EMPTY"


@pytest.mark.anyio
async def test_empty_non_root_partition_can_be_deleted():
    partition = _make_partition(is_root=False)
    session = AsyncMock()
    session.scalar = AsyncMock(side_effect=[partition, None])
    session.add = MagicMock()
    session.delete = AsyncMock()
    session.commit = AsyncMock()
    service = PartitionService(session)

    await service.delete_partition(_make_vault(), partition.partition_id, _make_claims())

    session.delete.assert_awaited_once_with(partition)
