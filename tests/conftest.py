"""Shared pytest fixtures for VaultCore tests.

Environment variables are set at module level (before any app imports) so that
pydantic-settings can initialise Settings() without a real .env file.
"""

import os

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://test:test@localhost:5432/vaultcore_test")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("EVENT_BUS_REDIS_URL", "redis://localhost:6379/14")
os.environ.setdefault("ARTIFACT_BUCKET", "vaultcore-test-bucket")
os.environ.setdefault("GATEKEEPER_JWKS_URL", "https://gatekeeper.test.local/v1/.well-known/jwks.json")
os.environ.setdefault("GATEKEEPER_ISSUER", "https://gatekeeper.test.local")
os.environ.setdefault("MANIFEST_JWKS_URL", "https://manifest.test.local/v1/.well-known/jwks.json")

import pytest


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
