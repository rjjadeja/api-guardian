"""The tasks as the worker process runs them, and the health of the platform."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from celery.exceptions import Reject, Retry
from sqlalchemy.exc import OperationalError

from app.context import AppContext
from app.core.redis import QUEUE_KEY, WORKER_TICK_KEY
from app.core.settings import get_settings
from app.ingestion.schemas import QueuedBatch, StoredEvent
from app.jobs import tasks

from .conftest import REDIS_URL, START, Api, Service, make_settings, one, running_api

ENVIRONMENT = {
    "REDIS_URL": REDIS_URL,
    "JWT_SECRET": "test-secret-" + "0" * 32,
    "APP_ENCRYPTION_KEY": "test-key-" + "0" * 32,
    "DEMO_MODE": "false",
}


@pytest.fixture
def worker(ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A worker that uses the database of the tests."""
    for name, value in ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(tasks, "RETRY_SECONDS", 0)
    get_settings.cache_clear()
    yield
    tasks._close()
    get_settings.cache_clear()


def payload(service: Service) -> dict[str, Any]:
    now = datetime.now(UTC)
    stored = StoredEvent(
        ts=now, method="GET", route="/a", status=200, latency_ms=5.0, credentials_present=True,
        authenticated=True, client_key="client-1", response_bytes=10, ip=None, owner_key=None,
        resource_key=None, resource_sequential=None,
    )  # fmt: skip
    queued = QueuedBatch(
        service_id=service.id, batch_id=uuid4(), received_at=now, sdk_name="python", sdk_version="1.0.0",
        events=[stored],
    )  # fmt: skip
    return queued.model_dump(mode="json")


async def test_from_the_queue_to_the_rollup(worker: None, service: Service, ctx: AppContext) -> None:
    def work() -> None:
        body = payload(service)
        tasks.persist_batch(body)
        tasks.persist_batch(body)
        tasks.rollup()
        tasks.detect_due()
        tasks.demo_tick()
        tasks.maintenance_tick()
        tasks._close()

    await asyncio.to_thread(work)
    assert (await one(ctx, "SELECT sum(request_count) AS n FROM metric_minute"))["n"] == 1
    assert await ctx.redis.get(WORKER_TICK_KEY)
    assert (await one(ctx, "SELECT count(*) AS n FROM job_run"))["n"] == 1


async def test_errors_of_a_batch(worker: None, service: Service, monkeypatch: pytest.MonkeyPatch) -> None:
    problem: list[Exception] = [OperationalError("", None, ConnectionRefusedError())]

    async def fail(*_: Any) -> None:
        raise problem[0]

    def work() -> None:
        monkeypatch.setattr(tasks.runtime().store, "persist", fail)
        with pytest.raises(Reject) as rejected:
            tasks.persist_batch(payload(service))
        assert rejected.value.requeue, "accepted events wait for the database"
        problem[0] = ValueError("bad row")
        monkeypatch.setattr(
            tasks.persist_batch, "retry", lambda **values: Retry("later", values["exc"], values["countdown"])
        )
        with pytest.raises(Retry):
            tasks.persist_batch(payload(service))
        tasks._close()

    await asyncio.to_thread(work)


class TestHealth:
    async def test_states(self, api: Api, ctx: AppContext) -> None:
        async def health() -> tuple[int, str]:
            response = await api.client.get("/health")
            return response.status_code, response.json()["status"]

        assert await health() == (200, "degraded"), "no worker has run"
        await ctx.redis.set(WORKER_TICK_KEY, START.isoformat())
        assert await health() == (200, "ok")
        await ctx.redis.rpush(QUEUE_KEY, *["x"] * ctx.settings.ingest_queue_max)  # type: ignore[misc]
        assert await health() == (200, "degraded")

    async def test_database_is_away(self, database_url: str) -> None:
        away = AppContext.create(
            make_settings("postgresql://nobody:nothing@localhost:1/none"), pool_size=1, max_overflow=0
        )
        async with running_api(away) as api:
            response = await api.client.get("/health")
            assert (response.status_code, response.json()["status"]) == (503, "unavailable")
            assert response.json()["database"] == "down"
        await away.close()
