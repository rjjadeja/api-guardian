"""Second transaction of the pipeline: recompute whole minutes from raw events."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta
from uuid import UUID

from app.core.clock import MINUTE, Clock, floor_minute
from app.core.db import Conn, Database, execute, fetch_all
from app.detection.histogram import BUCKETS

BATCH_MINUTES = 120
REEVALUATION_LIMIT = timedelta(minutes=60)
MAX_KEYS = 200
MAX_RESOURCES = 300
MIN_ROUTE_RESOURCES = 5

IS_FAILURE = "(e.authenticated IS FALSE OR e.status = 401)"
IS_SUCCESS = "e.status BETWEEN 200 AND 299"


def _count(condition: str) -> str:
    return f"count(*) FILTER (WHERE {condition})::int"


def _upsert(table: str, keys: Sequence[str], columns: Sequence[str], select: str) -> str:
    updates = ", ".join(f"{column} = EXCLUDED.{column}" for column in columns)
    names = ", ".join([*keys, *columns])
    return f"INSERT INTO {table} ({names})\n{select}\nON CONFLICT ({', '.join(keys)}) DO UPDATE SET {updates}"


METRIC_COLUMNS = {
    "request_count": "count(*)::int",
    "count_2xx": _count(IS_SUCCESS),
    "count_3xx": _count("e.status BETWEEN 300 AND 399"),
    "count_4xx": _count("e.status BETWEEN 400 AND 499"),
    "count_5xx": _count("e.status >= 500"),
    "count_401": _count("e.status = 401"),
    "count_403": _count("e.status = 403"),
    "count_404": _count("e.status = 404"),
    "auth_failure_count": _count(IS_FAILURE),
    "auth_success_count": _count(f"e.authenticated AND {IS_SUCCESS}"),
    "no_credential_count": _count("NOT e.credentials_present"),
    "unauth_success_count": _count(f"NOT e.credentials_present AND {IS_SUCCESS}"),
    "latency_sum_ms": "sum(e.latency_ms::float8)",
    "latency_max_ms": "max(e.latency_ms)",
    "latency_p50_ms": "percentile_cont(0.5) WITHIN GROUP (ORDER BY e.latency_ms)",
    "latency_p95_ms": "percentile_cont(0.95) WITHIN GROUP (ORDER BY e.latency_ms)",
    "latency_p99_ms": "percentile_cont(0.99) WITHIN GROUP (ORDER BY e.latency_ms)",
    "latency_hist": "ARRAY[" + ", ".join(_count(f"b.i = {i}") for i in range(BUCKETS)) + "]",
    "response_bytes_sum": "coalesce(sum(e.response_bytes), 0)::bigint",
}

EVENTS = """
unnest(CAST(:minutes AS timestamptz[])) AS t(minute)
JOIN request_event e ON e.service_id = :service_id
 AND e.ts >= t.minute AND e.ts < t.minute + interval '1 minute'
"""

METRICS_SQL = _upsert(
    "metric_minute",
    ("service_id", "minute", "endpoint_id"),
    tuple(METRIC_COLUMNS),
    f"""SELECT e.service_id, t.minute, e.endpoint_id, {", ".join(METRIC_COLUMNS.values())}
FROM {EVENTS}
CROSS JOIN LATERAL (
  SELECT least(63, greatest(0,
    ceil(4 * ln(greatest(e.latency_ms::float8, 1)) / ln(2::float8) - 1e-9)))::int AS i
) b
GROUP BY e.service_id, t.minute, e.endpoint_id""",
)

ACTORS = f"""
SELECT t.minute, a.actor_kind, a.actor_key, e.endpoint_id, e.status, {IS_FAILURE} AS failed,
       e.owner_key, e.resource_key, e.resource_sequential
FROM {EVENTS}
CROSS JOIN LATERAL (VALUES
  ('CLIENT', e.client_key),
  ('IP', CASE WHEN e.client_key IS NULL OR {IS_FAILURE} THEN host(e.ip) END)
) AS a(actor_kind, actor_key)
WHERE a.actor_key IS NOT NULL
"""

CLIENT_COLUMNS = {
    "request_count": "count(*)::int",
    "success_count": _count(IS_SUCCESS),
    "error_count": _count("e.status >= 400 AND e.status <> 401"),
    "auth_failure_count": _count("e.failed"),
    "write_count": _count("p.method IN ('POST', 'PUT', 'PATCH', 'DELETE')"),
    "delete_count": _count("p.method = 'DELETE'"),
    "sensitive_write_count": _count("p.is_sensitive AND p.method IN ('POST', 'PUT', 'PATCH', 'DELETE')"),
    "sensitive_delete_count": _count("p.is_sensitive AND p.method = 'DELETE'"),
    "distinct_endpoints": "count(DISTINCT e.endpoint_id)::int",
    "endpoint_ids": f"(array_agg(DISTINCT e.endpoint_id))[1:{MAX_KEYS}]",
    "distinct_owners": "count(DISTINCT e.owner_key)::int",
    "owner_keys": (
        "coalesce((array_agg(DISTINCT e.owner_key) FILTER (WHERE e.owner_key IS NOT NULL))"
        f"[1:{MAX_KEYS}], '{{}}')"
    ),
    "distinct_resources": "max(r.resources)::int",
    "seq_true": _count("e.resource_sequential"),
    "seq_evaluated": _count("e.resource_sequential IS NOT NULL"),
}

CLIENTS_SQL = _upsert(
    "client_minute",
    ("service_id", "minute", "actor_kind", "actor_key"),
    tuple(CLIENT_COLUMNS),
    f"""WITH actor_event AS MATERIALIZED ({ACTORS}), route AS (
  SELECT minute, actor_kind, actor_key, endpoint_id, count(DISTINCT resource_key) AS resources
  FROM actor_event GROUP BY 1, 2, 3, 4
)
SELECT p.service_id, e.minute, e.actor_kind, e.actor_key, {", ".join(CLIENT_COLUMNS.values())}
FROM actor_event e
JOIN route r USING (minute, actor_kind, actor_key, endpoint_id)
JOIN endpoint p ON p.id = e.endpoint_id
GROUP BY p.service_id, e.minute, e.actor_kind, e.actor_key""",
)

ROUTE_COLUMNS = {
    "request_count": "count(*)::int",
    "distinct_resources": "count(DISTINCT e.resource_key)::int",
    "resource_keys": (
        f"(array_agg(DISTINCT e.resource_key) FILTER (WHERE e.resource_key IS NOT NULL))[1:{MAX_RESOURCES}]"
    ),
    "not_found_count": _count("e.status = 404"),
    "seq_true": _count("e.resource_sequential"),
    "seq_evaluated": _count("e.resource_sequential IS NOT NULL"),
}

ROUTES_SQL = _upsert(
    "client_route_minute",
    ("service_id", "minute", "actor_kind", "actor_key", "endpoint_id"),
    tuple(ROUTE_COLUMNS),
    f"""SELECT CAST(:service_id AS uuid), e.minute, e.actor_kind, e.actor_key, e.endpoint_id,
       {", ".join(ROUTE_COLUMNS.values())}
FROM ({ACTORS}) e
GROUP BY e.minute, e.actor_kind, e.actor_key, e.endpoint_id
HAVING count(DISTINCT e.resource_key) >= {MIN_ROUTE_RESOURCES}""",
)

CLAIM = """
DELETE FROM dirty_minute d USING (
  SELECT service_id, minute FROM dirty_minute {condition}
  ORDER BY minute DESC LIMIT :limit FOR UPDATE SKIP LOCKED
) claimed
WHERE d.service_id = claimed.service_id AND d.minute = claimed.minute
RETURNING d.service_id, d.minute
"""


async def recompute(conn: Conn, service_id: UUID, minutes: Sequence[datetime]) -> None:
    """Replace the rollup rows of these minutes. Running it again gives the same rows."""
    for statement in (METRICS_SQL, CLIENTS_SQL, ROUTES_SQL):
        await execute(conn, statement, service_id=service_id, minutes=list(minutes))


async def _with_raw_events(conn: Conn, minutes: Sequence[datetime]) -> list[datetime]:
    """Drop minutes whose partition is gone; partial data must not replace complete rows."""
    rows = await fetch_all(
        conn,
        """SELECT m AS minute FROM unnest(CAST(:minutes AS timestamptz[])) AS m
           WHERE to_regclass('request_event_' || to_char(m AT TIME ZONE 'UTC', 'YYYYMMDD')) IS NOT NULL
           ORDER BY m""",
        minutes=list(minutes),
    )
    return [row["minute"] for row in rows]


async def rollup_dirty(db: Database, clock: Clock, service_id: UUID | None = None) -> set[UUID]:
    """Recompute up to 120 marked minutes and return the services that changed."""
    condition = "WHERE service_id = :service_id" if service_id is not None else ""
    params = {"service_id": service_id} if service_id is not None else {}
    async with db.begin() as conn:
        claimed = await fetch_all(conn, CLAIM.format(condition=condition), limit=BATCH_MINUTES, **params)
        by_service: dict[UUID, list[datetime]] = defaultdict(list)
        for row in claimed:
            by_service[row["service_id"]].append(row["minute"])
        for service, minutes in sorted(by_service.items()):
            present = await _with_raw_events(conn, minutes)
            if present:
                await recompute(conn, service, present)
                await _request_reevaluation(conn, service, present, clock.now())
    return set(by_service)


async def _request_reevaluation(
    conn: Conn, service_id: UUID, minutes: Sequence[datetime], now: datetime
) -> None:
    recent = [minute for minute in minutes if now - minute <= REEVALUATION_LIMIT]
    if not recent:
        return
    await execute(
        conn,
        """UPDATE service s SET reeval_from = least(s.reeval_from, late.minute)
           FROM (SELECT min(m) AS minute FROM unnest(CAST(:minutes AS timestamptz[])) AS m
                 JOIN service w ON w.id = :id AND m <= w.detection_watermark) late
           WHERE s.id = :id AND late.minute IS NOT NULL""",
        id=service_id,
        minutes=recent,
    )


async def record_platform_minutes(db: Database, clock: Clock) -> None:
    """Record that the pipeline is running; a gap of up to three minutes counts as running."""
    current = floor_minute(clock.now())
    async with db.begin() as conn:
        await execute(
            conn,
            """INSERT INTO platform_minute (minute)
               SELECT generate_series(
                 CASE WHEN last.minute >= :current - interval '3 minutes' THEN last.minute ELSE :current END,
                 CAST(:current AS timestamptz), interval '1 minute')
               FROM (SELECT max(minute) AS minute FROM platform_minute WHERE minute <= :current) last
               ON CONFLICT DO NOTHING""",
            current=current,
        )


async def pending_until(conn: Conn, service_id: UUID, minute: datetime) -> bool:
    """Whether a minute up to and including `minute` still waits for its rollup."""
    rows = await fetch_all(
        conn,
        "SELECT 1 FROM dirty_minute WHERE service_id = :id AND minute < :end LIMIT 1",
        id=service_id,
        end=minute + MINUTE,
    )
    return bool(rows)
