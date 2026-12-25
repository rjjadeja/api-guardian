"""The pipeline counts every event once, whatever happens to a worker."""

from __future__ import annotations

import asyncio
import os
import random
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.context import AppContext
from app.core.clock import MINUTE, FrozenClock
from app.ingestion import repository
from app.ingestion.persist import BatchStore
from app.ingestion.schemas import QueuedBatch, StoredEvent
from app.metrics import rollup
from app.metrics.rollup import rollup_dirty

from .conftest import START, Api, Rows, Service, batch, event, make_settings

BACKEND = Path(__file__).resolve().parents[2]
COUNTS = """SELECT e.method, e.route, m.minute, m.request_count FROM metric_minute m
            JOIN endpoint e ON e.id = m.endpoint_id ORDER BY 1, 2, 3"""


def queued(service_id: UUID, times: list[datetime], route: str = "/a", **changes: Any) -> QueuedBatch:
    events = [
        StoredEvent(
            **{
                "ts": ts, "method": "GET", "route": route, "status": 200, "latency_ms": 5.0,
                "response_bytes": None, "client_key": "c", "ip": None, "owner_key": None,
                "resource_key": None, "resource_sequential": None, "credentials_present": True,
                "authenticated": True, **changes,
            }
        )
        for ts in times
    ]  # fmt: skip
    return QueuedBatch(
        service_id=service_id,
        batch_id=uuid4(),
        received_at=START,
        sdk_name="python",
        sdk_version="1",
        events=events,
    )


async def roll_up_all(ctx: AppContext) -> None:
    while await rollup_dirty(ctx.db, ctx.clock):
        pass


async def test_same_batch_twice_counts_once(ctx: AppContext, service: Service, rows: Rows) -> None:
    store = BatchStore(ctx.db, ctx.clock)
    work = queued(service.id, [START - MINUTE] * 10)
    assert await store.persist(work)
    assert not await store.persist(work)
    await roll_up_all(ctx)
    assert not await store.persist(work)
    await roll_up_all(ctx)
    assert [row["request_count"] for row in await rows(COUNTS)] == [10]


async def test_same_batch_twice_over_http(api: Api, service: Service, rows: Rows) -> None:
    body = batch([event(START - MINUTE) for _ in range(5)])
    for _ in range(2):
        response = await api.ingest(service, body)
        assert response.status_code == 202
        assert response.json()["accepted"] == 5
    assert (await rows("SELECT count(*) AS n FROM request_event"))[0]["n"] == 5


async def test_concurrent_deliveries_of_one_batch(ctx: AppContext, service: Service, rows: Rows) -> None:
    work = queued(service.id, [START - MINUTE] * 20)
    stores = [BatchStore(ctx.db, ctx.clock) for _ in range(8)]
    results = await asyncio.gather(*(store.persist(work) for store in stores))
    assert results.count(True) == 1
    assert (await rows("SELECT count(*) AS n FROM request_event"))[0]["n"] == 20


@pytest.mark.parametrize(
    "step",
    ["insert_batch", "ensure_partition", "upsert_endpoints", "copy_events", "mark_dirty", "note_traffic"],
)
async def test_failure_at_any_step_stores_nothing(
    ctx: AppContext, service: Service, rows: Rows, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    original = getattr(repository, step)

    async def fail_afterwards(*arguments: Any) -> Any:
        await original(*arguments)
        raise ConnectionError("worker lost")

    store = BatchStore(ctx.db, ctx.clock)
    work = queued(service.id, [START - MINUTE] * 7)
    with monkeypatch.context() as patch:
        patch.setattr(repository, step, fail_afterwards)
        with pytest.raises(ConnectionError):
            await store.persist(work)
    for table in ("request_event", "ingest_batch", "dirty_minute", "endpoint"):
        assert (await rows(f"SELECT count(*) AS n FROM {table}"))[0]["n"] == 0, table
    assert await store.persist(work)
    await roll_up_all(ctx)
    assert [row["request_count"] for row in await rows(COUNTS)] == [7]


KILLED_WORKER = """
import asyncio, os, sys
from app.context import AppContext
from app.core.settings import Settings
from app.ingestion import repository
from app.ingestion.persist import BatchStore
from app.ingestion.schemas import QueuedBatch
from app.metrics import rollup

step = sys.argv[1]
work = QueuedBatch.model_validate_json(sys.stdin.read())

def die(module, name):
    original = getattr(module, name)
    async def wrapper(*arguments):
        await original(*arguments)
        os._exit(9)
    setattr(module, name, wrapper)

async def main():
    ctx = AppContext.create(Settings())
    if step == "copy_events":
        die(repository, "copy_events")
    await BatchStore(ctx.db, ctx.clock).persist(work)
    if step == "after_commit":
        os._exit(9)
    die(rollup, "recompute")
    await rollup.rollup_dirty(ctx.db, ctx.clock)

asyncio.run(main())
"""


@pytest.mark.parametrize("step", ["copy_events", "after_commit", "rollup"])
async def test_killed_worker(
    ctx: AppContext, service: Service, rows: Rows, database_url: str, step: str
) -> None:
    """A real process ends without any clean up; the batch is then delivered again."""
    work = queued(service.id, [START - MINUTE] * 11)
    settings = make_settings(database_url)
    environment = {
        **os.environ,
        "DATABASE_URL": database_url,
        "REDIS_URL": settings.redis_url.get_secret_value(),
        "JWT_SECRET": settings.jwt_secret.get_secret_value(),
        "APP_ENCRYPTION_KEY": settings.app_encryption_key.get_secret_value(),
        "DEMO_MODE": "false",
    }
    done = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-c", KILLED_WORKER, step],
        input=work.model_dump_json(),
        text=True,
        env=environment,
        cwd=BACKEND,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 9, done.stderr
    stored = step != "copy_events"
    assert await BatchStore(ctx.db, ctx.clock).persist(work) is not stored
    await roll_up_all(ctx)
    assert [row["request_count"] for row in await rows(COUNTS)] == [11]
    assert (await rows("SELECT count(*) AS n FROM dirty_minute"))[0]["n"] == 0


async def test_failed_rollup_is_repeated(
    ctx: AppContext, service: Service, rows: Rows, monkeypatch: pytest.MonkeyPatch
) -> None:
    await BatchStore(ctx.db, ctx.clock).persist(queued(service.id, [START - MINUTE] * 4))
    original = rollup.recompute

    async def broken(*arguments: Any) -> None:
        await original(*arguments)
        raise ConnectionError

    with monkeypatch.context() as patch:
        patch.setattr(rollup, "recompute", broken)
        with pytest.raises(ConnectionError):
            await rollup_dirty(ctx.db, ctx.clock)
    assert await rows(COUNTS) == []
    await roll_up_all(ctx)
    assert [row["request_count"] for row in await rows(COUNTS)] == [4]


async def test_events_that_commit_during_a_rollup_are_counted(
    ctx: AppContext, service: Service, rows: Rows, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second batch has to wait for the lock and then marks the minute again."""
    store = BatchStore(ctx.db, ctx.clock)
    await store.persist(queued(service.id, [START - MINUTE] * 3))
    original = rollup.recompute
    second: list[asyncio.Task[bool]] = []

    async def slow(*arguments: Any) -> None:
        await original(*arguments)
        second.append(asyncio.create_task(store.persist(queued(service.id, [START - MINUTE] * 2))))
        await asyncio.sleep(0.5)
        assert not second[0].done()

    with monkeypatch.context() as patch:
        patch.setattr(rollup, "recompute", slow)
        await rollup_dirty(ctx.db, ctx.clock)
    assert await second[0]
    await roll_up_all(ctx)
    assert [row["request_count"] for row in await rows(COUNTS)] == [5]


async def test_twenty_concurrent_senders(
    ctx: AppContext, service: Service, rows: Rows, clock: FrozenClock
) -> None:
    """Batches, repeated deliveries and rollups run at the same time; the result is a direct count."""
    rng = random.Random(3)
    expected: Counter[tuple[str, datetime]] = Counter()
    deliveries = []
    for _ in range(20):
        for _ in range(4):
            route = f"/r{rng.randrange(5)}"
            times = [START - timedelta(seconds=rng.randrange(600)) for _ in range(50)]
            work = queued(service.id, times, route)
            for ts in times:
                expected[route, ts.replace(second=0, microsecond=0)] += 1
            deliveries += [work] * rng.choice([1, 1, 2])
    rng.shuffle(deliveries)
    running = True

    async def keep_rolling() -> None:
        while running:
            await rollup_dirty(ctx.db, clock)
            await asyncio.sleep(0.01)

    rollers = [asyncio.create_task(keep_rolling()) for _ in range(2)]
    stores = [BatchStore(ctx.db, clock) for _ in range(4)]
    limit = asyncio.Semaphore(20)

    async def deliver(number: int, work: QueuedBatch) -> None:
        async with limit:
            await stores[number % 4].persist(work)

    await asyncio.gather(*(deliver(number, work) for number, work in enumerate(deliveries)))
    running = False
    await asyncio.gather(*rollers)
    await roll_up_all(ctx)
    found = {(row["route"], row["minute"]): row["request_count"] for row in await rows(COUNTS)}
    assert found == dict(expected)
    clients = await rows("SELECT sum(request_count)::int AS n FROM client_minute WHERE actor_kind = 'CLIENT'")
    assert clients[0]["n"] == 20 * 4 * 50


async def test_batch_across_midnight(
    ctx: AppContext, service: Service, rows: Rows, clock: FrozenClock
) -> None:
    clock.set(START.replace(hour=0, minute=0, second=20))
    times = [clock.now() - timedelta(seconds=40), clock.now() - timedelta(seconds=5)]
    assert await BatchStore(ctx.db, clock).persist(queued(service.id, times))
    stored = await rows("SELECT tableoid::regclass::text AS name FROM request_event ORDER BY ts")
    assert [row["name"] for row in stored] == ["request_event_20260113", "request_event_20260114"]
    await roll_up_all(ctx)
    assert [row["request_count"] for row in await rows(COUNTS)] == [1, 1]


async def test_minute_without_its_partition_is_not_recomputed(
    ctx: AppContext, service: Service, rows: Rows
) -> None:
    from app.core.db import execute

    await BatchStore(ctx.db, ctx.clock).persist(queued(service.id, [START - MINUTE] * 6))
    await roll_up_all(ctx)
    async with ctx.db.begin() as conn:
        await execute(conn, "DROP TABLE request_event_20260114")
        await repository.mark_dirty(conn, service.id, [START.replace(second=0) - MINUTE], START)
    await roll_up_all(ctx)
    assert [row["request_count"] for row in await rows(COUNTS)] == [6]


async def test_batch_of_a_deleted_service_is_dropped(ctx: AppContext) -> None:
    assert not await BatchStore(ctx.db, ctx.clock).persist(queued(uuid4(), [START]))
