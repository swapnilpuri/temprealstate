"""Tests for Idempotency-Key handling (spec §18.1): "Same key within 24 hours returns original
response without creating a duplicate."
"""

import uuid

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from starlette.applications import Starlette

from app.core.idempotency import IdempotencyMiddleware


class _FakeRedis:
    """Minimal in-memory stand-in for the subset of the Redis API the middleware uses."""

    def __init__(self):
        self._store: dict[str, str] = {}

    async def get(self, key):
        return self._store.get(key)

    async def setex(self, key, ttl, value):
        self._store[key] = value


def _make_app():
    from fastapi import FastAPI

    app = FastAPI()
    app.state.cache_redis = _FakeRedis()
    app.add_middleware(IdempotencyMiddleware)

    counter = {"n": 0}

    @app.post("/v1/widgets")
    async def create_widget():
        counter["n"] += 1
        return {"widget_id": counter["n"]}

    app.state._counter = counter
    return app


def test_same_idempotency_key_returns_original_response_not_a_new_one():
    app = _make_app()
    key = str(uuid.uuid4())

    with TestClient(app) as c:
        first = c.post("/v1/widgets", headers={"Idempotency-Key": key})
        second = c.post("/v1/widgets", headers={"Idempotency-Key": key})

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json()
    # The handler must have only actually run once — the second call is a cache hit.
    assert app.state._counter["n"] == 1


def test_different_idempotency_keys_both_execute():
    app = _make_app()

    with TestClient(app) as c:
        first = c.post("/v1/widgets", headers={"Idempotency-Key": str(uuid.uuid4())})
        second = c.post("/v1/widgets", headers={"Idempotency-Key": str(uuid.uuid4())})

    assert first.json() != second.json()
    assert app.state._counter["n"] == 2


def test_no_idempotency_key_header_always_executes():
    app = _make_app()

    with TestClient(app) as c:
        first = c.post("/v1/widgets")
        second = c.post("/v1/widgets")

    assert first.json() != second.json()
    assert app.state._counter["n"] == 2


def test_get_requests_are_not_affected_by_idempotency_key():
    app = _make_app()

    @app.get("/v1/widgets/ping")
    async def ping():
        app.state._counter["n"] += 1
        return {"ok": True}

    key = str(uuid.uuid4())
    with TestClient(app) as c:
        c.get("/v1/widgets/ping", headers={"Idempotency-Key": key})
        c.get("/v1/widgets/ping", headers={"Idempotency-Key": key})

    assert app.state._counter["n"] == 2
