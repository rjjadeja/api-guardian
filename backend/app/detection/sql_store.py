"""Rollup access for the worker. Windows are aggregated in the database to keep transfers small."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from app.core.clock import MINUTE
from app.core.db import Conn, Row, fetch_all, fetch_value
from app.detection import defaults
from app.detection.detectors.endpoints import gap_in_days
from app.detection.histogram import sum_sql
from app.detection.registry import MAX_CONSECUTIVE
from app.detection.store import ContributionSubject, EndpointMinute
from app.detection.types import (
    ActorWindow,
    EndpointId,
    EndpointInfo,
    EndpointWindow,
    OwnerWindow,
    RollupWindow,
    RouteWindow,
    SubjectKind,
)
from app.metrics.repository import COVERED_MINUTES

ENDPOINT_WINDOWS = f"""
SELECT v.window_end, v.minutes, m.endpoint_id, sum(m.request_count)::int AS request_count,
       sum(m.count_4xx)::int AS count_4xx, sum(m.count_401)::int AS count_401,
       sum(m.count_403)::int AS count_403, sum(m.count_404)::int AS count_404,
       sum(m.count_5xx)::int AS count_5xx, sum(m.unauth_success_count)::int AS unauth_success_count,
       max(m.latency_max_ms)::float8 AS latency_max_ms,
       CASE WHEN v.minutes = 5 THEN {sum_sql("m.latency_hist")} ELSE '{{}}' END AS latency_hist
FROM unnest(CAST(:ends AS timestamptz[]), CAST(:minutes AS int[])) AS v(window_end, minutes)
JOIN metric_minute m ON m.service_id = :service_id
 AND m.minute >= v.window_end - v.minutes * interval '1 minute' AND m.minute < v.window_end
GROUP BY v.window_end, v.minutes, m.endpoint_id
"""

ACTOR_WINDOWS = """
WITH selected AS MATERIALIZED (
  SELECT v.window_end, c.* FROM unnest(CAST(:ends AS timestamptz[])) AS v(window_end)
  JOIN client_minute c ON c.service_id = :service_id
   AND c.minute >= v.window_end - interval '5 minutes' AND c.minute < v.window_end
)
SELECT s.window_end, s.actor_kind, s.actor_key, sum(s.request_count)::int AS request_count,
       sum(s.success_count)::int AS success_count, sum(s.error_count)::int AS error_count,
       sum(s.auth_failure_count)::int AS auth_failure_count, sum(s.write_count)::int AS write_count,
       sum(s.delete_count)::int AS delete_count,
       sum(s.sensitive_write_count)::int AS sensitive_write_count,
       sum(s.sensitive_delete_count)::int AS sensitive_delete_count,
       sum(s.seq_true)::int AS seq_true, sum(s.seq_evaluated)::int AS seq_evaluated,
       (SELECT count(DISTINCT id)::int FROM selected i, unnest(i.endpoint_ids) AS id
        WHERE i.window_end = s.window_end AND i.actor_kind = s.actor_kind AND i.actor_key = s.actor_key)
         AS distinct_endpoints,
       (SELECT count(DISTINCT key)::int FROM selected i, unnest(i.owner_keys) AS key
        WHERE i.window_end = s.window_end AND i.actor_kind = s.actor_kind AND i.actor_key = s.actor_key)
         AS distinct_owners
FROM selected s GROUP BY s.window_end, s.actor_kind, s.actor_key
HAVING sum(s.request_count) >= :min_requests
"""

OWNER_WINDOWS = """
WITH totals AS (
  SELECT c.actor_key, sum(c.request_count)::int AS request_count, sum(c.success_count)::int AS success_count
  FROM client_minute c
  WHERE c.service_id = :service_id AND c.actor_kind = 'CLIENT' AND c.minute >= :start AND c.minute < :end
  GROUP BY c.actor_key
), owners AS (
  SELECT c.actor_key, count(DISTINCT key)::int AS distinct_owners
  FROM client_minute c, unnest(c.owner_keys) AS key
  WHERE c.service_id = :service_id AND c.actor_kind = 'CLIENT' AND c.minute >= :start AND c.minute < :end
  GROUP BY c.actor_key HAVING count(DISTINCT key) > 1
)
SELECT * FROM owners JOIN totals USING (actor_key)
"""

ROUTE_WINDOWS = """
WITH totals AS (
  SELECT actor_kind, actor_key, endpoint_id, sum(request_count)::int AS request_count,
         sum(not_found_count)::int AS not_found_count, sum(seq_true)::int AS seq_true,
         sum(seq_evaluated)::int AS seq_evaluated
  FROM client_route_minute WHERE service_id = :service_id AND minute >= :start AND minute < :end
  GROUP BY 1, 2, 3
), resources AS (
  SELECT actor_kind, actor_key, endpoint_id, count(DISTINCT key)::int AS distinct_resources
  FROM client_route_minute, unnest(resource_keys) AS key
  WHERE service_id = :service_id AND minute >= :start AND minute < :end
  GROUP BY 1, 2, 3
)
SELECT * FROM totals JOIN resources USING (actor_kind, actor_key, endpoint_id)
"""

# The smallest number of requests that any rule on actors can react to, at the lowest threshold.
MIN_ACTOR_REQUESTS = 5


class SqlRollupStore:
    def __init__(self, conn: Conn, service_id: UUID) -> None:
        self._conn = conn
        self._service_id = service_id

    async def window(self, end: datetime, endpoints: Mapping[EndpointId, EndpointInfo]) -> RollupWindow:
        ends = [end - i * MINUTE for i in range(MAX_CONSECUTIVE)]
        short, long = await self._endpoints(ends)
        start = end - timedelta(minutes=5)
        return RollupWindow(
            end=end,
            endpoints_5m=short,
            endpoints_15m=long,
            actors_5m=await self._actors(ends),
            clients_15m=await self._owners(end - timedelta(minutes=15), end),
            routes_5m=await self._routes(start, end),
            active_days=await self._active_days(start, end, endpoints),
            covered=await self._covered(end),
        )

    async def _fetch(self, sql: str, **params: Any) -> Sequence[Row]:
        return await fetch_all(self._conn, sql, service_id=self._service_id, **params)

    async def _endpoints(
        self, ends: Sequence[datetime]
    ) -> tuple[list[dict[EndpointId, EndpointWindow]], dict[EndpointId, EndpointWindow]]:
        rows = await self._fetch(ENDPOINT_WINDOWS, ends=[*ends, ends[0]], minutes=[*(5 for _ in ends), 15])
        short: list[dict[EndpointId, EndpointWindow]] = [{} for _ in ends]
        long: dict[EndpointId, EndpointWindow] = {}
        for row in rows:
            values = {name: row[name] for name in EndpointWindow.__dataclass_fields__}
            target = long if row["minutes"] == 15 else short[ends.index(row["window_end"])]
            target[row["endpoint_id"]] = EndpointWindow(**values)
        return short, long

    async def _actors(self, ends: Sequence[datetime]) -> list[dict[tuple[SubjectKind, str], ActorWindow]]:
        result: list[dict[tuple[SubjectKind, str], ActorWindow]] = [{} for _ in ends]
        for row in await self._fetch(ACTOR_WINDOWS, ends=list(ends), min_requests=MIN_ACTOR_REQUESTS):
            kind, key = SubjectKind(row["actor_kind"]), row["actor_key"]
            values = {name: row[name] for name in ActorWindow.__dataclass_fields__ if name in row}
            result[ends.index(row["window_end"])][kind, key] = ActorWindow(kind=kind, key=key, **values)
        return result

    async def _owners(self, start: datetime, end: datetime) -> list[OwnerWindow]:
        return [
            OwnerWindow(row["actor_key"], row["request_count"], row["success_count"], row["distinct_owners"])
            for row in await self._fetch(OWNER_WINDOWS, start=start, end=end)
        ]

    async def _routes(self, start: datetime, end: datetime) -> list[RouteWindow]:
        return [
            RouteWindow(
                kind=SubjectKind(row["actor_kind"]),
                key=row["actor_key"],
                endpoint_id=row["endpoint_id"],
                request_count=row["request_count"],
                distinct_resources=row["distinct_resources"],
                not_found_count=row["not_found_count"],
                seq_true=row["seq_true"],
                seq_evaluated=row["seq_evaluated"],
            )
            for row in await self._fetch(ROUTE_WINDOWS, start=start, end=end)
        ]

    async def _active_days(
        self, start: datetime, end: datetime, endpoints: Mapping[EndpointId, EndpointInfo]
    ) -> dict[EndpointId, int]:
        result = {}
        for endpoint in endpoints.values():
            since, resumed = endpoint.quiet_since, endpoint.resumed_at
            if since is None or resumed is None or not start <= resumed < end:
                continue
            days = min(gap_in_days(since, resumed), defaults.QUIET_HISTORY_DAYS)
            result[endpoint.id] = int(
                await fetch_value(
                    self._conn,
                    """SELECT count(DISTINCT day) FROM endpoint_client_rate_day
                       WHERE service_id = :service_id AND day > :since AND day < :until""",
                    service_id=self._service_id,
                    since=(resumed - timedelta(days=days)).date(),
                    until=resumed.date(),
                )
            )
        return result

    async def _covered(self, end: datetime) -> frozenset[datetime]:
        start = end - timedelta(minutes=defaults.DROP_COVERED_MINUTES)
        return frozenset(row["minute"] for row in await self._fetch(COVERED_MINUTES, start=start, end=end))

    async def endpoint_minutes(
        self, endpoint_id: EndpointId, start: datetime, end: datetime
    ) -> list[EndpointMinute]:
        rows = await self._fetch(
            """SELECT minute, request_count, count_5xx, count_4xx - count_401 - count_403 AS count_4xx,
                      latency_p95_ms::float8 AS p95_ms, latency_p99_ms::float8 AS p99_ms
               FROM metric_minute
               WHERE service_id = :service_id AND endpoint_id = :endpoint_id
                 AND minute >= :start AND minute < :end ORDER BY minute""",
            endpoint_id=endpoint_id,
            start=start,
            end=end,
        )
        return [EndpointMinute(**row) for row in rows]

    async def first_contribution(
        self, subject: ContributionSubject, start: datetime, end: datetime
    ) -> datetime | None:
        params: dict[str, Any] = {}
        if subject.kind in {SubjectKind.CLIENT, SubjectKind.IP}:
            table = "client_minute" if subject.endpoint_id is None else "client_route_minute"
            condition = "AND actor_kind = :kind AND actor_key = :key"
            params |= {"kind": subject.kind, "key": subject.key}
        else:
            table, condition = "metric_minute", ""
        if subject.endpoint_id is not None:
            condition += " AND endpoint_id = :endpoint_id"
            params["endpoint_id"] = subject.endpoint_id
        rows = await self._fetch(
            f"""SELECT min(minute) AS minute FROM {table}
                WHERE service_id = :service_id AND minute >= :start AND minute < :end
                  AND {subject.column} > 0 {condition}""",
            start=start,
            end=end,
            **params,
        )
        first: datetime | None = rows[0]["minute"]
        return first

    async def service_minutes(self, start: datetime, end: datetime) -> dict[datetime, int]:
        rows = await self._fetch(
            """SELECT minute, sum(request_count)::int AS requests FROM metric_minute
               WHERE service_id = :service_id AND minute >= :start AND minute < :end GROUP BY minute""",
            start=start,
            end=end,
        )
        return {row["minute"]: row["requests"] for row in rows}
