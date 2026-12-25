from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from app.core.db import Conn, Row, execute, fetch_all, fetch_one, fetch_value
from app.detection.histogram import sum_sql

NEW_AGE = timedelta(days=7)
DAY = timedelta(hours=24)
IS_EXPOSED = "(e.unauth_success_seen AND NOT e.is_public)"

# Traffic to the collective entries for unknown and surplus routes is not one endpoint.
IS_NEW = """(e.route NOT LIKE '\\_\\_%'
  AND e.first_seen_at > CAST(:now AS timestamptz) - CAST(:new_age AS interval)
  AND s.learning_completed_at IS NOT NULL AND e.first_seen_at > s.learning_completed_at)"""
IS_QUIET = "(e.last_seen_at < CAST(:now AS timestamptz) - q.days * interval '1 day')"

ENDPOINTS = f"""
FROM endpoint e JOIN service s ON s.id = e.service_id
CROSS JOIN LATERAL (
  SELECT coalesce((SELECT t.effective_value FROM detector_threshold t
                   WHERE t.service_id = e.service_id AND t.detector = 'QUIET_ENDPOINT'),
                  CAST(:quiet_days AS float8)) AS days
) q
LEFT JOIN LATERAL (
  SELECT coalesce(sum(m.request_count), 0)::int AS requests, sum(m.count_5xx)::int AS errors,
         max(m.latency_max_ms)::float8 AS latency_max, {sum_sql("m.latency_hist")} AS latency_hist
  FROM metric_minute m
  WHERE m.service_id = e.service_id AND m.endpoint_id = e.id
    AND m.minute >= CAST(:now AS timestamptz) - CAST(:day AS interval)
) r ON true
"""
COLUMNS = f"""
e.*, {IS_NEW} AS is_new, {IS_QUIET} AS is_quiet, {IS_EXPOSED} AS is_exposed,
r.requests AS requests_24h, r.errors, r.latency_max, r.latency_hist
"""
FLAGS = {
    "exposed": IS_EXPOSED,
    "new": IS_NEW,
    "quiet": IS_QUIET,
    "sensitive": "e.is_sensitive",
    "undocumented": "NOT e.is_documented",
}
ORDER = {
    "route": "e.route, e.method",
    "-last_seen_at": "e.last_seen_at DESC, e.id",
    "-requests_24h": "r.requests DESC, e.id",
}


def _times(now: datetime, quiet_days: float) -> dict[str, Any]:
    return {"now": now, "new_age": NEW_AGE, "day": DAY, "quiet_days": quiet_days}


async def list_endpoints(
    conn: Conn,
    service_id: UUID,
    now: datetime,
    quiet_days: float,
    *,
    q: str | None,
    method: str | None,
    flag: str | None,
    sort: str,
    limit: int,
    offset: int,
) -> tuple[int, Sequence[Row]]:
    conditions = ["e.service_id = :service_id"]
    params: dict[str, Any] = {"service_id": service_id}
    if q:
        conditions.append("strpos(lower(e.route), lower(:q)) > 0")
        params["q"] = q
    if method:
        conditions.append("e.method = :method")
        params["method"] = method
    if flag:
        conditions.append(FLAGS[flag])
    params |= _times(now, quiet_days)
    where = " AND ".join(conditions)
    total = await fetch_value(conn, f"SELECT count(*) {ENDPOINTS} WHERE {where}", **params)
    rows = await fetch_all(
        conn,
        f"SELECT {COLUMNS} {ENDPOINTS} WHERE {where} ORDER BY {ORDER[sort]} LIMIT :limit OFFSET :offset",
        limit=limit,
        offset=offset,
        **params,
    )
    return int(total), rows


async def get_endpoint(
    conn: Conn, tenant_id: UUID, endpoint_id: int, now: datetime, quiet_days: float
) -> Row | None:
    return await fetch_one(
        conn,
        f"SELECT {COLUMNS} {ENDPOINTS} WHERE e.id = :id AND s.tenant_id = :tenant_id",
        id=endpoint_id,
        tenant_id=tenant_id,
        **_times(now, quiet_days),
    )


async def update_flags(conn: Conn, endpoint_id: int, flags: Mapping[str, bool]) -> None:
    """A public endpoint is expected to answer without credentials; otherwise this is learned again."""
    assignments = [f"{name} = :{name}" for name in flags]
    if "is_public" in flags:
        assignments.append(
            """auth_expectation = CASE WHEN :is_public THEN 'OPEN'
                 WHEN is_public THEN 'UNKNOWN' ELSE auth_expectation END"""
        )
    await execute(
        conn, f"UPDATE endpoint SET {', '.join(assignments)} WHERE id = :id", id=endpoint_id, **flags
    )
