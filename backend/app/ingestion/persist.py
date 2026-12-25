"""First transaction of the pipeline: store a batch once and mark its minutes for a rollup."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import date

from sqlalchemy.exc import IntegrityError

from app.core.clock import Clock, floor_minute
from app.core.db import Conn, Database, lock
from app.ingestion import repository
from app.ingestion.repository import EndpointSighting
from app.ingestion.schemas import QueuedBatch, StoredEvent

logger = logging.getLogger(__name__)

MAX_ENDPOINTS = 500
OTHER = "__other__"


class BatchStore:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock
        self._known_days: set[date] = set()

    async def persist(self, batch: QueuedBatch) -> bool:
        """Store the batch. False means that it was a duplicate or that its service is gone."""
        days = {event.ts.date() for event in batch.events}
        try:
            async with self._db.begin() as conn:
                if not await repository.insert_batch(conn, batch, self._clock.now()):
                    return False
                for day in sorted(days - self._known_days):
                    await repository.ensure_partition(conn, day)
                await self._store(conn, batch)
        except IntegrityError as error:
            if getattr(error.orig, "sqlstate", None) != "23503":
                raise
            logger.info("batch of a deleted service dropped", extra={"service_id": str(batch.service_id)})
            return False
        self._known_days |= days
        return True

    async def _store(self, conn: Conn, batch: QueuedBatch) -> None:
        events = await _limit_endpoints(conn, batch)
        ids = await repository.upsert_endpoints(conn, batch.service_id, sightings(events))
        await repository.copy_events(
            conn,
            [
                (
                    batch.service_id,
                    ids[e.method, e.route],
                    e.ts,
                    e.status,
                    e.latency_ms,
                    e.response_bytes,
                    e.client_key,
                    e.ip,
                    e.owner_key,
                    e.resource_key,
                    e.resource_sequential,
                    e.credentials_present,
                    e.authenticated,
                )
                for e in events
            ],
        )
        times = [event.ts for event in events]
        minutes = sorted({floor_minute(ts) for ts in times})
        await repository.mark_dirty(conn, batch.service_id, minutes, self._clock.now())
        await repository.note_traffic(conn, batch.service_id, min(times), max(times))


async def _limit_endpoints(conn: Conn, batch: QueuedBatch) -> Sequence[StoredEvent]:
    """Map new routes to `__other__` once a service has the maximum number of endpoints."""
    wanted = {(event.method, event.route) for event in batch.events}
    new = wanted - await repository.known_endpoints(conn, batch.service_id, wanted)
    if not new:
        return batch.events
    await lock(conn, f"endpoints:{batch.service_id}")
    new = wanted - await repository.known_endpoints(conn, batch.service_id, wanted)
    room = max(0, MAX_ENDPOINTS - await repository.count_endpoints(conn, batch.service_id))
    surplus = set(sorted(new)[room:])
    if not surplus:
        return batch.events
    return [
        event.model_copy(update={"route": OTHER}) if (event.method, event.route) in surplus else event
        for event in batch.events
    ]


def sightings(events: Sequence[StoredEvent]) -> list[EndpointSighting]:
    """One entry per endpoint in key order; the same order everywhere prevents deadlocks."""
    groups: dict[tuple[str, str], list[StoredEvent]] = {}
    for event in events:
        groups.setdefault((event.method, event.route), []).append(event)
    result = []
    for (method, route), group in sorted(groups.items()):
        times = [event.ts for event in group]
        open_times = [e.ts for e in group if not e.credentials_present and 200 <= e.status < 300]
        result.append(
            EndpointSighting(
                method,
                route,
                min(times),
                max(times),
                min(open_times, default=None),
                max(open_times, default=None),
            )
        )
    return result
