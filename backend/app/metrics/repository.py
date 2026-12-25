from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from uuid import UUID

from app.core.clock import hour_of_week
from app.core.db import Conn, Row, fetch_all, fetch_one
from app.detection.histogram import sum_sql

HIST_SUM = sum_sql("m.latency_hist")

# Same order and sample minimums as `detection.baseline.FALLBACK`.
BASELINE_P95 = """
LEFT JOIN LATERAL (
  SELECT b.median FROM baseline b
  WHERE b.service_id = w.service_id AND b.subject_kind = 'ENDPOINT'
    AND b.subject_key = w.endpoint_id::text AND b.metric = 'ln_p95_5m' AND b.computed_at > :oldest
    AND ((b.scope = 'HOUR_OF_WEEK' AND b.slot = :hour_of_week AND b.sample_count >= 12)
      OR (b.scope = 'HOUR_OF_DAY' AND b.slot = :hour_of_day AND b.sample_count >= 36)
      OR (b.scope = 'ALL' AND b.sample_count >= 72))
  ORDER BY array_position(ARRAY['HOUR_OF_WEEK', 'HOUR_OF_DAY', 'ALL'], b.scope)
  LIMIT 1
) b ON true
"""


async def endpoint_windows(
    conn: Conn, service_ids: Sequence[UUID], start: datetime, end: datetime
) -> Sequence[Row]:
    return await fetch_all(
        conn,
        f"""
        WITH w AS (
          SELECT m.service_id, m.endpoint_id, sum(m.request_count)::int AS request_count,
                 sum(m.count_5xx)::int AS count_5xx, max(m.latency_max_ms)::float8 AS latency_max_ms,
                 {HIST_SUM} AS latency_hist
          FROM metric_minute m
          WHERE m.service_id = ANY(:service_ids) AND m.minute >= :start AND m.minute < :end
          GROUP BY m.service_id, m.endpoint_id
        )
        SELECT w.*, e.method, e.route, b.median AS baseline_ln_p95
        FROM w JOIN endpoint e ON e.id = w.endpoint_id
        {BASELINE_P95}
        ORDER BY w.request_count DESC, w.endpoint_id
        """,
        service_ids=list(service_ids),
        start=start,
        end=end,
        oldest=end - timedelta(days=28),
        hour_of_week=hour_of_week(start),
        hour_of_day=start.hour,
    )


async def learning_progress(conn: Conn, service_id: UUID) -> Row:
    row = await fetch_one(
        conn,
        """SELECT coalesce(sum(request_count), 0)::bigint AS requests, count(DISTINCT minute) AS minutes
           FROM metric_minute WHERE service_id = :service_id""",
        service_id=service_id,
    )
    assert row is not None
    return row


async def series(
    conn: Conn, service_id: UUID, endpoint_id: int | None, start: datetime, end: datetime, step: timedelta
) -> Sequence[Row]:
    endpoint_filter = "AND m.endpoint_id = :endpoint_id" if endpoint_id is not None else ""
    params = {"endpoint_id": endpoint_id} if endpoint_id is not None else {}
    return await fetch_all(
        conn,
        f"""
        SELECT date_bin(:step, m.minute, timestamptz '1970-01-01 00:00:00+00') AS bucket,
               sum(m.request_count)::int AS request_count, sum(m.count_2xx)::int AS count_2xx,
               sum(m.count_3xx)::int AS count_3xx, sum(m.count_4xx)::int AS count_4xx,
               sum(m.count_5xx)::int AS count_5xx, sum(m.auth_failure_count)::int AS auth_failure_count,
               max(m.latency_max_ms)::float8 AS latency_max_ms, {HIST_SUM} AS latency_hist
        FROM metric_minute m
        WHERE m.service_id = :service_id AND m.minute >= :start AND m.minute < :end {endpoint_filter}
        GROUP BY 1 ORDER BY 1
        """,
        service_id=service_id,
        start=start,
        end=end,
        step=step,
        **params,
    )


# A minute counts as covered when the pipeline was running, or when it processed traffic of the service.
COVERED_MINUTES = """
SELECT p.minute FROM platform_minute p WHERE p.minute >= :start AND p.minute < :end
UNION
SELECT m.minute FROM metric_minute m
WHERE m.service_id = :service_id AND m.minute >= :start AND m.minute < :end
"""


async def covered_minutes(
    conn: Conn, service_id: UUID, start: datetime, end: datetime, step: timedelta
) -> dict[datetime, int]:
    rows = await fetch_all(
        conn,
        f"""SELECT date_bin(:step, c.minute, timestamptz '1970-01-01 00:00:00+00') AS bucket,
                   count(*)::int AS minutes
            FROM ({COVERED_MINUTES}) c GROUP BY 1""",
        service_id=service_id,
        start=start,
        end=end,
        step=step,
    )
    return {row["bucket"]: row["minutes"] for row in rows}


async def newest_minute(conn: Conn, service_id: UUID) -> Row | None:
    return await fetch_one(
        conn,
        f"""
        SELECT m.minute, sum(m.request_count)::int AS request_count, sum(m.count_5xx)::int AS error_count,
               sum(m.count_4xx)::int AS count_4xx,
               max(m.latency_max_ms)::float8 AS latency_max_ms, {HIST_SUM} AS latency_hist
        FROM metric_minute m
        WHERE m.service_id = :service_id
          AND m.minute = (SELECT max(minute) FROM metric_minute WHERE service_id = :service_id)
        GROUP BY m.minute
        """,
        service_id=service_id,
    )
