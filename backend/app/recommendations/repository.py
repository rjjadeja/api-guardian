from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Any
from uuid import UUID

from app.core.db import Conn, Row, execute, fetch_all, fetch_value
from app.detection.baseline_repository import NOT_IN_INCIDENT
from app.detection.histogram import BUCKETS, sum_sql

CLIENTS = 20
RATE_BUCKET = "least(63, greatest(0, ceil(4 * ln(r.requests::float8) / ln(2::float8) - 1e-9)))::int"
RATE_HIST = ", ".join(f"count(*) FILTER (WHERE {RATE_BUCKET} = {i})::int" for i in range(BUCKETS))

RATE_SAMPLES = f"""
WITH m AS (
  SELECT service_id, endpoint_id, client_key, date_trunc('minute', ts, 'UTC') AS minute,
         count(*)::int AS requests
  FROM request_event
  WHERE service_id = :service_id AND ts >= :start AND ts < :end AND client_key IS NOT NULL
  GROUP BY 1, 2, 3, 4
), r AS (SELECT * FROM m WHERE {NOT_IN_INCIDENT})
INSERT INTO endpoint_client_rate_day
  (service_id, day, endpoint_id, client_minutes, distinct_clients, max_rate, rate_hist)
SELECT r.service_id, CAST(:day AS date), r.endpoint_id, count(*)::int, count(DISTINCT r.client_key)::int,
       max(r.requests), ARRAY[{RATE_HIST}]
FROM r GROUP BY r.service_id, r.endpoint_id
ON CONFLICT (service_id, day, endpoint_id) DO UPDATE SET
  client_minutes = EXCLUDED.client_minutes, distinct_clients = EXCLUDED.distinct_clients,
  max_rate = EXCLUDED.max_rate, rate_hist = EXCLUDED.rate_hist
"""


async def sample_rates(conn: Conn, service_id: UUID, day: date, start: datetime, end: datetime) -> None:
    """Count requests per client and minute of one day, by endpoint."""
    await execute(conn, RATE_SAMPLES, service_id=service_id, day=day, start=start, end=end)


async def endpoint_rates(conn: Conn, service_id: UUID) -> Sequence[Row]:
    return await fetch_all(
        conn,
        f"""SELECT e.id, e.method, e.route, count(d.day)::int AS days,
                   coalesce(sum(d.client_minutes), 0)::int AS client_minutes,
                   coalesce(max(d.distinct_clients), 0)::int AS distinct_clients,
                   coalesce(max(d.max_rate), 0)::int AS max_rate, {sum_sql("d.rate_hist")} AS rate_hist
            FROM endpoint e LEFT JOIN endpoint_client_rate_day d
              ON d.service_id = e.service_id AND d.endpoint_id = e.id
            WHERE e.service_id = :service_id AND e.route NOT IN ('__unmatched__', '__other__')
            GROUP BY e.id ORDER BY e.route, e.method""",
        service_id=service_id,
    )


async def client_rates(conn: Conn, service_id: UUID) -> Sequence[Row]:
    """Rates of the clients with the most requests: how many minutes had each rate."""
    return await fetch_all(
        conn,
        f"""WITH m AS (
              SELECT c.* FROM client_minute c WHERE c.service_id = :service_id AND c.actor_kind = 'CLIENT'
            ), usable AS (SELECT m.actor_key, m.minute, m.request_count FROM m WHERE {NOT_IN_INCIDENT}),
            top AS (
              SELECT actor_key, count(DISTINCT (minute AT TIME ZONE 'UTC')::date)::int AS days
              FROM usable GROUP BY actor_key ORDER BY sum(request_count) DESC, actor_key LIMIT {CLIENTS}
            )
            SELECT u.actor_key, t.days, u.request_count AS rate, count(*)::int AS minutes
            FROM usable u JOIN top t USING (actor_key) GROUP BY 1, 2, 3 ORDER BY 1, 3""",
        service_id=service_id,
    )


async def stored(conn: Conn, service_id: UUID) -> Sequence[Row]:
    return await fetch_all(
        conn, "SELECT * FROM rate_limit_recommendation WHERE service_id = :id", id=service_id
    )


async def replace(conn: Conn, service_id: UUID, items: Sequence[dict[str, Any]]) -> None:
    """Store the current recommendations and remove those of subjects that no longer qualify."""
    for item in items:
        updates = ", ".join(f"{name} = EXCLUDED.{name}" for name in item)
        await execute(
            conn,
            f"""INSERT INTO rate_limit_recommendation (service_id, {", ".join(item)})
                VALUES (:service_id, {", ".join(f":{name}" for name in item)})
                ON CONFLICT (service_id, subject_kind, subject_key) DO UPDATE SET {updates}""",
            service_id=service_id,
            **item,
        )
    await execute(
        conn,
        """DELETE FROM rate_limit_recommendation WHERE service_id = :service_id
             AND NOT (subject_kind || ':' || subject_key = ANY(:kept))""",
        service_id=service_id,
        kept=[f"{item['subject_kind']}:{item['subject_key']}" for item in items],
    )


async def list_recommendations(
    conn: Conn, service_id: UUID, kind: str | None, limit: int, offset: int
) -> tuple[int, Sequence[Row]]:
    where = "r.service_id = :service_id"
    params: dict[str, Any] = {"service_id": service_id}
    if kind is not None:
        where += " AND r.subject_kind = :kind"
        params["kind"] = kind
    total = await fetch_value(
        conn, f"SELECT count(*) FROM rate_limit_recommendation r WHERE {where}", **params
    )
    rows = await fetch_all(
        conn,
        f"""SELECT r.*, e.method AS endpoint_method, e.route AS endpoint_route
            FROM rate_limit_recommendation r LEFT JOIN endpoint e ON e.id = r.endpoint_id WHERE {where}
            ORDER BY r.subject_kind DESC, r.limit_per_minute DESC, r.subject_key
            LIMIT :limit OFFSET :offset""",
        limit=limit,
        offset=offset,
        **params,
    )
    return int(total), rows
