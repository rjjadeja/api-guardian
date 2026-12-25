"""SQL of the ingestion transaction."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from app.core.db import Conn, Row, copy_rows, execute, fetch_all, fetch_one, fetch_value, lock
from app.ingestion.schemas import QueuedBatch

EVENT_COLUMNS = (
    "service_id", "endpoint_id", "ts", "status", "latency_ms", "response_bytes", "client_key", "ip",
    "owner_key", "resource_key", "resource_sequential", "credentials_present", "authenticated",
)  # fmt: skip


@dataclass(frozen=True)
class EndpointSighting:
    """What one batch says about one endpoint."""

    method: str
    route: str
    first_ts: datetime
    last_ts: datetime
    first_open: datetime | None  # first and last 2xx answer without credentials
    last_open: datetime | None


async def key_by_hash(conn: Conn, key_hash: bytes) -> Row | None:
    return await fetch_one(
        conn,
        """SELECT k.id, k.service_id, s.public_ref FROM ingest_key k JOIN service s ON s.id = k.service_id
           WHERE k.key_hash = :hash AND k.revoked_at IS NULL""",
        hash=key_hash,
    )


async def touch_key(conn: Conn, key_id: UUID, now: datetime) -> None:
    await execute(
        conn,
        """UPDATE ingest_key SET last_used_at = :now
           WHERE id = :id AND (last_used_at IS NULL OR last_used_at < :before)""",
        id=key_id,
        now=now,
        before=now - timedelta(minutes=1),
    )


async def insert_batch(conn: Conn, batch: QueuedBatch, now: datetime) -> bool:
    """Record the batch in the ledger. False means that it has been stored before."""
    inserted = await execute(
        conn,
        """INSERT INTO ingest_batch
             (service_id, batch_id, received_at, persisted_at, event_count, sdk_name, sdk_version)
           VALUES (:service_id, :batch_id, :received_at, :now, :event_count, :sdk_name, :sdk_version)
           ON CONFLICT DO NOTHING""",
        service_id=batch.service_id,
        batch_id=batch.batch_id,
        received_at=batch.received_at,
        now=now,
        event_count=len(batch.events),
        sdk_name=batch.sdk_name,
        sdk_version=batch.sdk_version,
    )
    return inserted == 1


def partition_name(day: date) -> str:
    return f"request_event_{day:%Y%m%d}"


async def ensure_partition(conn: Conn, day: date) -> None:
    name = partition_name(day)
    if await partition_exists(conn, day):
        return
    await lock(conn, "partitions")
    await execute(
        conn,
        f"CREATE TABLE IF NOT EXISTS {name} PARTITION OF request_event "
        f"FOR VALUES FROM ('{day} 00:00:00+00') TO ('{day + timedelta(days=1)} 00:00:00+00')",
    )


async def partition_exists(conn: Conn, day: date) -> bool:
    return await fetch_value(conn, "SELECT to_regclass(:name)", name=partition_name(day)) is not None


async def count_endpoints(conn: Conn, service_id: UUID) -> int:
    return int(await fetch_value(conn, "SELECT count(*) FROM endpoint WHERE service_id = :id", id=service_id))


async def known_endpoints(
    conn: Conn, service_id: UUID, endpoints: Collection[tuple[str, str]]
) -> set[tuple[str, str]]:
    rows = await fetch_all(
        conn,
        """SELECT e.method, e.route FROM endpoint e
           JOIN unnest(CAST(:methods AS text[]), CAST(:routes AS text[])) AS wanted(method, route)
             ON wanted.method = e.method AND wanted.route = e.route
           WHERE e.service_id = :service_id""",
        service_id=service_id,
        methods=[method for method, _ in endpoints],
        routes=[route for _, route in endpoints],
    )
    return {(row["method"], row["route"]) for row in rows}


UPSERT_ENDPOINTS = """
INSERT INTO endpoint AS e (service_id, method, route, first_seen_at, last_seen_at,
                           unauth_success_seen, first_unauth_success_at, last_unauth_success_at)
SELECT :service_id, u.method, u.route, u.first_ts, u.last_ts,
       u.first_open IS NOT NULL, u.first_open, u.last_open
FROM unnest(CAST(:methods AS text[]), CAST(:routes AS text[]), CAST(:first_ts AS timestamptz[]),
            CAST(:last_ts AS timestamptz[]), CAST(:first_open AS timestamptz[]),
            CAST(:last_open AS timestamptz[]))
     AS u(method, route, first_ts, last_ts, first_open, last_open)
ORDER BY u.method, u.route
ON CONFLICT (service_id, method, route) DO UPDATE SET
  quiet_since   = CASE WHEN EXCLUDED.first_seen_at - e.last_seen_at >= interval '1 day'
                       THEN e.last_seen_at ELSE e.quiet_since END,
  resumed_at    = CASE WHEN EXCLUDED.first_seen_at - e.last_seen_at >= interval '1 day'
                       THEN EXCLUDED.first_seen_at ELSE e.resumed_at END,
  first_seen_at = least(e.first_seen_at, EXCLUDED.first_seen_at),
  last_seen_at  = greatest(e.last_seen_at, EXCLUDED.last_seen_at),
  unauth_success_seen     = e.unauth_success_seen OR EXCLUDED.unauth_success_seen,
  first_unauth_success_at = least(e.first_unauth_success_at, EXCLUDED.first_unauth_success_at),
  last_unauth_success_at  = greatest(e.last_unauth_success_at, EXCLUDED.last_unauth_success_at)
RETURNING id, method, route
"""


async def upsert_endpoints(
    conn: Conn, service_id: UUID, seen: Sequence[EndpointSighting]
) -> dict[tuple[str, str], int]:
    rows = await fetch_all(
        conn,
        UPSERT_ENDPOINTS,
        service_id=service_id,
        methods=[s.method for s in seen],
        routes=[s.route for s in seen],
        first_ts=[s.first_ts for s in seen],
        last_ts=[s.last_ts for s in seen],
        first_open=[s.first_open for s in seen],
        last_open=[s.last_open for s in seen],
    )
    return {(row["method"], row["route"]): row["id"] for row in rows}


async def copy_events(conn: Conn, rows: Iterable[Sequence[Any]]) -> None:
    await copy_rows(conn, "request_event", EVENT_COLUMNS, rows)


async def mark_dirty(conn: Conn, service_id: UUID, minutes: Sequence[datetime], now: datetime) -> None:
    """Request a rollup. The update waits for a rollup that is just consuming the same row."""
    await execute(
        conn,
        """INSERT INTO dirty_minute (service_id, minute, marked_at)
           SELECT :service_id, m, :now FROM unnest(CAST(:minutes AS timestamptz[])) AS m ORDER BY m
           ON CONFLICT (service_id, minute) DO UPDATE SET marked_at = EXCLUDED.marked_at""",
        service_id=service_id,
        minutes=list(minutes),
        now=now,
    )


async def note_traffic(conn: Conn, service_id: UUID, first: datetime, last: datetime) -> None:
    await execute(
        conn,
        """UPDATE service SET first_event_at = least(first_event_at, :first),
                              last_event_at = greatest(last_event_at, :last)
           WHERE id = :id AND (last_event_at IS NULL OR last_event_at < :stale OR first_event_at > :first)""",
        id=service_id,
        first=first,
        last=last,
        stale=last - timedelta(seconds=10),
    )
