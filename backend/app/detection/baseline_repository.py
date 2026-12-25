"""Reading history for baselines and the model, and storing the results."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import numpy as np

from app.core.clock import MINUTE
from app.core.db import Conn, execute, fetch_all, fetch_value
from app.detection.baseline import (
    BUCKET_MINUTES,
    OWNER_BUCKET_MINUTES,
    BaselineRow,
    ClientBuckets,
    EndpointBuckets,
    classify_auth,
    usable_buckets,
)
from app.detection.histogram import BUCKETS, sum_sql
from app.detection.types import Scope
from app.metrics.repository import COVERED_MINUTES

SETTLED_AFTER = timedelta(minutes=30)
ENDPOINTS_AT_ONCE = 50
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
NOT_IN_INCIDENT = """
NOT EXISTS (SELECT 1 FROM incident i WHERE i.service_id = m.service_id AND i.state IN ('ACTIVE', 'CLOSED')
            AND m.minute BETWEEN date_trunc('minute', i.started_at) AND i.last_activity_at)
"""


def epoch_minute(moment: datetime) -> int:
    return (moment - EPOCH) // MINUTE


def from_epoch_minute(value: int) -> datetime:
    return EPOCH + value * MINUTE


async def bucket_starts(
    conn: Conn, service_id: UUID, now: datetime, history: timedelta, width: int, hour: int | None = None
) -> list[int]:
    """Epoch minutes of the usable buckets, optionally of one hour of the day only."""
    start = now - history
    rows = await fetch_all(
        conn,
        f"""SELECT minute FROM ({COVERED_MINUTES}) c
            WHERE CAST(:hour AS int) IS NULL OR extract(hour FROM minute AT TIME ZONE 'UTC') = :hour""",
        service_id=service_id,
        start=start,
        end=now,
        hour=hour,
    )
    incidents = await fetch_all(
        conn,
        """SELECT started_at, last_activity_at FROM incident
           WHERE service_id = :service_id AND state IN ('ACTIVE', 'CLOSED') AND last_activity_at >= :start""",
        service_id=service_id,
        start=start,
    )
    excluded = [(epoch_minute(i["started_at"]), epoch_minute(i["last_activity_at"])) for i in incidents]
    newest = epoch_minute(now - SETTLED_AFTER)
    return usable_buckets((epoch_minute(row["minute"]) for row in rows), excluded, newest, width)


ENDPOINT_BUCKETS = f"""
SELECT b.start, m.endpoint_id, sum(m.request_count)::int AS requests, sum(m.count_5xx)::int AS errors_5xx,
       sum(m.count_4xx - m.count_401 - m.count_403)::int AS errors_4xx,
       max(m.latency_max_ms)::float8 AS latency_max, {sum_sql("m.latency_hist")} AS latency_hist
FROM unnest(CAST(:starts AS timestamptz[])) AS b(start)
JOIN metric_minute m ON m.service_id = :service_id AND m.endpoint_id = ANY(:endpoint_ids)
 AND m.minute >= b.start AND m.minute < b.start + interval '5 minutes'
GROUP BY b.start, m.endpoint_id
"""


async def endpoint_buckets(
    conn: Conn, service_id: UUID, starts: Sequence[int], endpoints: Sequence[tuple[int, datetime]]
) -> EndpointBuckets:
    ids = [endpoint_id for endpoint_id, _ in endpoints]
    shape = (len(starts), len(ids))
    result = EndpointBuckets(
        starts=np.array(starts, dtype=np.int64),
        endpoint_ids=ids,
        first_seen=np.array([epoch_minute(seen) for _, seen in endpoints], dtype=np.int64),
        requests=np.zeros(shape, dtype=np.int64),
        errors_5xx=np.zeros(shape, dtype=np.int64),
        errors_4xx=np.zeros(shape, dtype=np.int64),
        latency_max=np.zeros(shape),
        latency_hist=np.zeros((*shape, BUCKETS), dtype=np.int64),
    )
    row_of = {start: row for row, start in enumerate(starts)}
    column_of = {endpoint_id: column for column, endpoint_id in enumerate(ids)}
    for item in await fetch_all(
        conn,
        ENDPOINT_BUCKETS,
        service_id=service_id,
        starts=[from_epoch_minute(start) for start in starts],
        endpoint_ids=ids,
    ):
        at = row_of[epoch_minute(item["start"])], column_of[item["endpoint_id"]]
        result.requests[at] = item["requests"]
        result.errors_5xx[at] = item["errors_5xx"]
        result.errors_4xx[at] = item["errors_4xx"]
        result.latency_max[at] = item["latency_max"]
        result.latency_hist[at] = item["latency_hist"]
    return result


BUCKET_JOIN = """
FROM unnest(CAST(:starts AS timestamptz[])) AS b(start)
JOIN {table} m ON m.service_id = :service_id AND m.actor_kind = 'CLIENT'
 AND m.minute >= b.start AND m.minute < b.start + {width} * interval '1 minute'
"""

CLIENT_BUCKETS = f"""
WITH counts AS (
  SELECT b.start, m.actor_key, sum(m.request_count)::int AS request_count,
         sum(m.error_count)::int AS error_count, sum(m.auth_failure_count)::int AS auth_failure_count,
         sum(m.write_count)::int AS write_count, sum(m.delete_count)::int AS delete_count,
         sum(m.seq_true)::int AS seq_true, sum(m.seq_evaluated)::int AS seq_evaluated,
         max(m.distinct_resources) AS resources
  {BUCKET_JOIN.format(table="client_minute", width=BUCKET_MINUTES)}
  GROUP BY b.start, m.actor_key
), walked AS (
  SELECT start, actor_key, max(distinct_keys)::int AS resources FROM (
    SELECT b.start, m.actor_key, m.endpoint_id, count(DISTINCT key) AS distinct_keys
    {BUCKET_JOIN.format(table="client_route_minute", width=BUCKET_MINUTES)}
    CROSS JOIN LATERAL unnest(m.resource_keys) AS key
    GROUP BY b.start, m.actor_key, m.endpoint_id
  ) per_route GROUP BY start, actor_key
)
SELECT c.*, greatest(c.resources, w.resources) AS distinct_resources
FROM counts c LEFT JOIN walked w USING (start, actor_key)
"""

DISTINCT_KEYS = """
SELECT b.start, m.actor_key, count(DISTINCT key)::int AS distinct_keys
{join} LEFT JOIN LATERAL unnest(m.{column}) AS key ON true
GROUP BY b.start, m.actor_key
"""


async def _client_rows(conn: Conn, sql: str, service_id: UUID, starts: Sequence[int]) -> Sequence[Any]:
    return await fetch_all(
        conn, sql, service_id=service_id, starts=[from_epoch_minute(start) for start in starts]
    )


def _client_index(keys: Iterable[str]) -> tuple[list[str], np.ndarray[Any, np.dtype[np.int64]]]:
    index: dict[str, int] = {}
    codes = [index.setdefault(key, len(index)) for key in keys]
    return list(index), np.array(codes, dtype=np.int64)


async def client_buckets(conn: Conn, service_id: UUID, starts: Sequence[int]) -> ClientBuckets:
    rows = await _client_rows(conn, CLIENT_BUCKETS, service_id, starts)
    keys, client = _client_index(row["actor_key"] for row in rows)
    names = {
        "requests_5m": "request_count",
        "deletes_5m": "delete_count",
        "writes_5m": "write_count",
        "auth_failures_5m": "auth_failure_count",
        "resources_5m": "distinct_resources",
    }
    return ClientBuckets(
        keys,
        client,
        {metric: np.array([row[name] for row in rows], dtype=np.float64) for metric, name in names.items()},
    )


async def owner_buckets(conn: Conn, service_id: UUID, starts: Sequence[int]) -> ClientBuckets:
    join = BUCKET_JOIN.format(table="client_minute", width=OWNER_BUCKET_MINUTES)
    sql = DISTINCT_KEYS.format(join=join, column="owner_keys")
    rows = await _client_rows(conn, sql, service_id, starts)
    keys, client = _client_index(row["actor_key"] for row in rows)
    return ClientBuckets(
        keys, client, {"owners_15m": np.array([row["distinct_keys"] for row in rows], dtype=np.float64)}
    )


async def training_rows(conn: Conn, service_id: UUID, starts: Sequence[int]) -> dict[str, list[Any]]:
    """Counts per client and 5 minute bucket as columns, with the start as epoch minute."""
    columns: dict[str, list[Any]] = {}
    join = BUCKET_JOIN.format(table="client_minute", width=BUCKET_MINUTES)
    base = await _client_rows(conn, CLIENT_BUCKETS, service_id, starts)
    order = [(row["start"], row["actor_key"]) for row in base]
    columns["client"] = _client_index(key for _, key in order)[1].tolist()
    columns["start"] = [epoch_minute(start) for start, _ in order]
    for name in (
        "request_count", "error_count", "auth_failure_count", "write_count", "delete_count",
        "seq_true", "seq_evaluated",
    ):  # fmt: skip
        columns[name] = [row[name] for row in base]
    for name, column in (("distinct_endpoints", "endpoint_ids"), ("distinct_owners", "owner_keys")):
        sql = DISTINCT_KEYS.format(join=join, column=column)
        found = {
            (row["start"], row["actor_key"]): row["distinct_keys"]
            for row in await _client_rows(conn, sql, service_id, starts)
        }
        columns[name] = [found[key] for key in order]
    return columns


async def load_baselines(
    conn: Conn, service_id: UUID, hour_of_week: int, oldest: datetime
) -> list[BaselineRow]:
    rows = await fetch_all(
        conn,
        """SELECT subject_kind, subject_key, metric, scope, slot, sample_count, median, mad, p99
           FROM baseline WHERE service_id = :service_id AND computed_at > :oldest
             AND ((scope = 'HOUR_OF_WEEK' AND slot = :hour_of_week)
               OR (scope = 'HOUR_OF_DAY' AND slot = :hour_of_day) OR scope = 'ALL')""",
        service_id=service_id,
        oldest=oldest,
        hour_of_week=hour_of_week,
        hour_of_day=hour_of_week % 24,
    )
    return [BaselineRow(**{**row, "scope": Scope(row["scope"])}) for row in rows]


async def newest_computation(
    conn: Conn, service_id: UUID, scope: str, slot: int, kinds: Sequence[str]
) -> datetime | None:
    value: datetime | None = await fetch_value(
        conn,
        """SELECT max(computed_at) FROM baseline WHERE service_id = :service_id AND scope = :scope
             AND slot = :slot AND subject_kind = ANY(:kinds)""",
        service_id=service_id,
        scope=scope,
        slot=slot,
        kinds=list(kinds),
    )
    return value


async def save_baselines(
    conn: Conn, service_id: UUID, rows: Sequence[BaselineRow], now: datetime, *, seeded: bool = False
) -> None:
    if not rows:
        return
    fields = [asdict(row) for row in rows]
    await execute(
        conn,
        """INSERT INTO baseline (service_id, subject_kind, subject_key, metric, scope, slot, sample_count,
                                 median, mad, p99, computed_at, is_seeded)
           SELECT :service_id, u.*, :now, :seeded
           FROM unnest(CAST(:subject_kind AS text[]), CAST(:subject_key AS text[]), CAST(:metric AS text[]),
                       CAST(:scope AS text[]), CAST(:slot AS smallint[]), CAST(:sample_count AS int[]),
                       CAST(:median AS float8[]), CAST(:mad AS float8[]), CAST(:p99 AS float8[])) AS u
           ON CONFLICT (service_id, subject_kind, subject_key, metric, scope, slot) DO UPDATE SET
             sample_count = EXCLUDED.sample_count, median = EXCLUDED.median, mad = EXCLUDED.mad,
             p99 = EXCLUDED.p99, computed_at = EXCLUDED.computed_at, is_seeded = EXCLUDED.is_seeded""",
        service_id=service_id,
        now=now,
        seeded=seeded,
        **{name: [str(f[name]) if name == "scope" else f[name] for f in fields] for name in fields[0]},
    )


async def endpoints_of(conn: Conn, service_id: UUID) -> list[tuple[int, datetime]]:
    rows = await fetch_all(
        conn, "SELECT id, first_seen_at FROM endpoint WHERE service_id = :id ORDER BY id", id=service_id
    )
    return [(row["id"], row["first_seen_at"]) for row in rows]


async def update_auth_expectations(conn: Conn, service_id: UUID) -> None:
    """REQUIRED is never taken back here, so an exposure cannot teach the system that it is normal."""
    rows = await fetch_all(
        conn,
        f"""SELECT m.endpoint_id, sum(m.auth_success_count)::int AS authenticated,
                   sum(m.unauth_success_count)::int AS unauthenticated
            FROM metric_minute m JOIN endpoint e ON e.id = m.endpoint_id
            WHERE m.service_id = :service_id AND e.auth_expectation <> 'REQUIRED' AND NOT e.is_public
              AND {NOT_IN_INCIDENT}
            GROUP BY m.endpoint_id""",
        service_id=service_id,
    )
    decided = {
        row["endpoint_id"]: classify_auth(row["authenticated"], row["unauthenticated"]) for row in rows
    }
    await execute(
        conn,
        """UPDATE endpoint e SET auth_expectation = u.expectation
           FROM unnest(CAST(:ids AS int[]), CAST(:expectations AS text[])) AS u(id, expectation)
           WHERE e.id = u.id AND u.expectation <> 'UNKNOWN' AND e.auth_expectation <> u.expectation""",
        ids=list(decided),
        expectations=list(decided.values()),
    )
