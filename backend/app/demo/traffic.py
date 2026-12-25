"""Live traffic of the demo service. It is generated only while somebody uses the demo."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid5

import numpy as np
from apiguardian_sim import __version__
from apiguardian_sim.events import EventColumns, iter_events, owner_key, resource_key
from apiguardian_sim.rollups import frame_rows, summarise
from apiguardian_sim.routes import ROUTES
from apiguardian_sim.scenarios import Scenario, Simulation

from app.context import AppContext
from app.core.clock import MINUTE, floor_minute, iso
from app.core.db import Conn, Row, execute, fetch_all, fetch_one, try_lock
from app.core.redis import DEMO_ACTIVE_KEY
from app.demo import repository
from app.demo.constants import LOCK, POSITION_KEY, SERVICE_ID
from app.demo.rollups import delete_rollups, write_rollups
from app.demo.scenarios import SLICE, demo_profile, scenario_of, slice_start
from app.ingestion.persist import BatchStore
from app.ingestion.schemas import MAX_EVENTS, QueuedBatch, StoredEvent

MAX_PER_TICK = timedelta(seconds=30)
PAUSE = timedelta(minutes=2)
MAX_BACKFILL = timedelta(minutes=60)


def stored_event(event: Mapping[str, Any]) -> StoredEvent:
    owner, resource = event["owner_id"], event["resource_hash"]
    return StoredEvent(
        **{
            name: event[name]
            for name in (
                "ts", "method", "route", "status", "latency_ms", "response_bytes", "ip",
                "credentials_present", "authenticated", "resource_sequential",
            )
        },
        client_key=event["client_id"],
        owner_key=None if owner is None else owner_key(owner),
        resource_key=None if resource is None else resource_key(resource),
    )  # fmt: skip


def batches(simulation: Simulation, start: datetime, now: datetime) -> Iterator[QueuedBatch]:
    """Batches of one slice. Generating a slice again gives the same ids, so it is stored once."""
    for columns in simulation.slices(start, start + SLICE):
        events = [stored_event(event) for event in iter_events(columns)]
        for number, first in enumerate(range(0, len(events), MAX_EVENTS)):
            yield QueuedBatch(
                service_id=SERVICE_ID,
                batch_id=uuid5(SERVICE_ID, f"{iso(start)}/{number}"),
                received_at=now,
                sdk_name="simulator",
                sdk_version=__version__,
                events=events[first : first + MAX_EVENTS],
            )


async def generated_until(ctx: AppContext) -> datetime | None:
    value = await ctx.redis.get(POSITION_KEY)
    return datetime.fromisoformat(str(value)) if value else None


async def set_generated_until(ctx: AppContext, moment: datetime) -> None:
    await ctx.redis.set(POSITION_KEY, iso(moment))


async def tick(ctx: AppContext, store: BatchStore) -> bool:
    """Generate the traffic since the last tick. False means that nobody needs it."""
    async with ctx.db.begin() as guard:
        if not await try_lock(guard, LOCK) or not await repository.demo_service_exists(guard):
            return False
        run = await repository.running(guard)
        if run is None and not await ctx.redis.exists(DEMO_ACTIVE_KEY):
            return False
        now = ctx.clock.now()
        target = slice_start(now)
        position = await generated_until(ctx)
        if position is None or target - position > PAUSE:
            position = await _resume(ctx, now)
        scenarios = [await _scenario(guard, run)] if run is not None else []
        simulation = Simulation(demo_profile(), scenarios)
        stop = min(target, position + MAX_PER_TICK)
        while position < stop:
            for batch in batches(simulation, position, now):
                await store.persist(batch)
            position += SLICE
        await set_generated_until(ctx, position)
        if run is not None:
            await repository.advance(guard, run["id"], position)
    return True


async def _scenario(conn: Conn, run: Row) -> Scenario:
    earlier = await repository.earlier_runs(conn, run["scenario"], run["started_at"])
    return scenario_of(run["scenario"], run["seed"], run["started_at"], earlier)


async def _resume(ctx: AppContext, now: datetime) -> datetime:
    """Fill the gap of a pause with rollups of normal traffic, and continue with the current minute.

    The filled minutes are history: they are not evaluated as if they had been observed live.
    """
    current = floor_minute(now)
    async with ctx.db.begin() as conn:
        service = await fetch_one(conn, "SELECT last_event_at FROM service WHERE id = :id", id=SERVICE_ID)
        last = service["last_event_at"] if service else None
        start = current - MAX_BACKFILL
        if last is not None:
            start = max(start, floor_minute(last) + MINUTE)
        if start < current:
            await delete_rollups(conn, start)
            ids = await endpoint_ids(conn)
            columns = Simulation(demo_profile()).events(start, current)
            columns = columns.select(np.isin(columns.endpoint, list(ids)))
            await write_rollups(conn, frame_rows(summarise(columns), ids))
            await _mark_seen(conn, columns, ids, current)
        await execute(
            conn,
            """UPDATE service SET detection_watermark = :watermark, reeval_from = NULL,
                 last_event_at = greatest(last_event_at, :start) WHERE id = :id""",
            id=SERVICE_ID,
            watermark=current - MINUTE,
            start=start,
        )
    return max(start, current)


async def _mark_seen(conn: Conn, columns: EventColumns, ids: Mapping[int, int], moment: datetime) -> None:
    await execute(
        conn,
        """UPDATE endpoint SET last_seen_at = greatest(last_seen_at, :moment)
           WHERE service_id = :service_id AND id = ANY(:ids)""",
        service_id=SERVICE_ID,
        moment=moment - timedelta(seconds=1),
        ids=[ids[route] for route in set(columns.endpoint.tolist())],
    )


async def endpoint_ids(conn: Conn) -> dict[int, int]:
    """Stored endpoint ids by route number of the simulator."""
    rows = await fetch_all(
        conn, "SELECT id, method, route FROM endpoint WHERE service_id = :id", id=SERVICE_ID
    )
    numbers = {(route.method, route.path): number for number, route in enumerate(ROUTES)}
    return {numbers[row["method"], row["route"]]: row["id"] for row in rows}
