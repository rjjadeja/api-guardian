"""Rollups and detections in memory, so that virtual days run through the production engine."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from uuid import UUID

from apiguardian_sim.rollups import ClientRouteRow, ClientRow, MetricRow, Rollups

from app.core.clock import MINUTE
from app.detection import defaults
from app.detection.detectors.endpoints import gap_in_days
from app.detection.engine import Outcome
from app.detection.episodes import EPISODE_GAP, Detection
from app.detection.histogram import BUCKETS
from app.detection.registry import MAX_CONSECUTIVE
from app.detection.sql_store import MIN_ACTOR_REQUESTS
from app.detection.store import ContributionSubject, EndpointMinute
from app.detection.types import (
    ActorKey,
    ActorWindow,
    DetectionType,
    EndpointId,
    EndpointInfo,
    EndpointWindow,
    OwnerWindow,
    RollupWindow,
    RouteWindow,
    SubjectKind,
)
from app.incidents.correlator import INCIDENT_WINDOW
from app.incidents.model import Incident, IncidentState

SHORT, LONG = 5, 15
_SUMMED = (
    "request_count", "success_count", "error_count", "auth_failure_count", "write_count", "delete_count",
    "sensitive_write_count", "sensitive_delete_count", "seq_true", "seq_evaluated",
)  # fmt: skip


def _by_minute[T: (MetricRow, ClientRow, ClientRouteRow)](rows: Iterable[T]) -> dict[datetime, list[T]]:
    result: dict[datetime, list[T]] = defaultdict(list)
    for row in rows:
        result[row.minute].append(row)
    return result


class MemoryRollupStore:
    """`RollupStore` over rows of the simulator. `traffic_days` are days with traffic before them."""

    def __init__(self, rollups: Rollups, traffic_days: Collection[date] = ()) -> None:
        self._metrics = _by_minute(rollups.metrics)
        self._clients = _by_minute(rollups.clients)
        self._routes = _by_minute(rollups.client_routes)
        self._days = traffic_days
        self._endpoint_cache: dict[tuple[datetime, int], dict[EndpointId, EndpointWindow]] = {}
        self._actor_cache: dict[datetime, dict[ActorKey, ActorWindow]] = {}

    @staticmethod
    def _slice[T](source: Mapping[datetime, list[T]], start: datetime, end: datetime) -> list[T]:
        found = []
        minute = start
        while minute < end:
            found += source.get(minute, [])
            minute += MINUTE
        return found

    async def window(self, end: datetime, endpoints: Mapping[EndpointId, EndpointInfo]) -> RollupWindow:
        ends = [end - number * MINUTE for number in range(MAX_CONSECUTIVE)]
        oldest = ends[-1]
        self._endpoint_cache = {key: v for key, v in self._endpoint_cache.items() if key[0] >= oldest}
        self._actor_cache = {key: v for key, v in self._actor_cache.items() if key >= oldest}
        covered = frozenset(end - number * MINUTE for number in range(1, defaults.DROP_COVERED_MINUTES + 1))
        return RollupWindow(
            end=end,
            endpoints_5m=[self._endpoints(moment, SHORT) for moment in ends],
            endpoints_15m=self._endpoints(end, LONG),
            actors_5m=[self._actors(moment) for moment in ends],
            clients_15m=self._owners(end),
            routes_5m=self._route_windows(end),
            active_days=self._active_days(end, endpoints),
            covered=covered,
        )

    def _endpoints(self, end: datetime, minutes: int) -> dict[EndpointId, EndpointWindow]:
        if (end, minutes) in self._endpoint_cache:
            return self._endpoint_cache[end, minutes]
        groups: dict[EndpointId, list[MetricRow]] = defaultdict(list)
        for row in self._slice(self._metrics, end - minutes * MINUTE, end):
            groups[row.endpoint_id].append(row)
        result = {
            endpoint_id: EndpointWindow(
                endpoint_id=endpoint_id,
                request_count=sum(row.request_count for row in rows),
                count_4xx=sum(row.count_4xx for row in rows),
                count_401=sum(row.count_401 for row in rows),
                count_403=sum(row.count_403 for row in rows),
                count_404=sum(row.count_404 for row in rows),
                count_5xx=sum(row.count_5xx for row in rows),
                unauth_success_count=sum(row.unauth_success_count for row in rows),
                latency_max_ms=max(row.latency_max_ms for row in rows),
                latency_hist=(
                    [sum(values) for values in zip(*(row.latency_hist for row in rows), strict=True)]
                    if minutes == SHORT
                    else [0] * BUCKETS
                ),
            )
            for endpoint_id, rows in groups.items()
        }
        self._endpoint_cache[end, minutes] = result
        return result

    def _actors(self, end: datetime) -> dict[ActorKey, ActorWindow]:
        if end in self._actor_cache:
            return self._actor_cache[end]
        groups: dict[ActorKey, list[ClientRow]] = defaultdict(list)
        for row in self._slice(self._clients, end - SHORT * MINUTE, end):
            groups[SubjectKind(row.actor_kind), row.actor_key].append(row)
        result = {}
        for (kind, key), rows in groups.items():
            totals = {name: sum(getattr(row, name) for row in rows) for name in _SUMMED}
            if totals["request_count"] < MIN_ACTOR_REQUESTS:
                continue
            result[kind, key] = ActorWindow(
                kind=kind,
                key=key,
                distinct_endpoints=len({item for row in rows for item in row.endpoint_ids}),
                distinct_owners=len({item for row in rows for item in row.owner_keys}),
                **totals,
            )
        self._actor_cache[end] = result
        return result

    def _owners(self, end: datetime) -> list[OwnerWindow]:
        groups: dict[str, list[ClientRow]] = defaultdict(list)
        for row in self._slice(self._clients, end - LONG * MINUTE, end):
            if row.actor_kind == SubjectKind.CLIENT:
                groups[row.actor_key].append(row)
        windows = (
            OwnerWindow(
                key,
                sum(row.request_count for row in rows),
                sum(row.success_count for row in rows),
                len({item for row in rows for item in row.owner_keys}),
            )
            for key, rows in groups.items()
        )
        return [window for window in windows if window.distinct_owners > 1]

    def _route_windows(self, end: datetime) -> list[RouteWindow]:
        groups: dict[tuple[str, str, EndpointId], list[ClientRouteRow]] = defaultdict(list)
        for row in self._slice(self._routes, end - SHORT * MINUTE, end):
            groups[row.actor_kind, row.actor_key, row.endpoint_id].append(row)
        return [
            RouteWindow(
                kind=SubjectKind(kind),
                key=key,
                endpoint_id=endpoint_id,
                request_count=sum(row.request_count for row in rows),
                distinct_resources=len({item for row in rows for item in row.resource_keys}),
                not_found_count=sum(row.not_found_count for row in rows),
                seq_true=sum(row.seq_true for row in rows),
                seq_evaluated=sum(row.seq_evaluated for row in rows),
            )
            for (kind, key, endpoint_id), rows in groups.items()
        ]

    def _active_days(
        self, end: datetime, endpoints: Mapping[EndpointId, EndpointInfo]
    ) -> dict[EndpointId, int]:
        result = {}
        for endpoint in endpoints.values():
            since, resumed = endpoint.quiet_since, endpoint.resumed_at
            if since is None or resumed is None or not end - SHORT * MINUTE <= resumed < end:
                continue
            days = min(gap_in_days(since, resumed), defaults.QUIET_HISTORY_DAYS)
            first, last = (resumed - timedelta(days=days)).date(), resumed.date()
            result[endpoint.id] = sum(first < day < last for day in self._days)
        return result

    async def endpoint_minutes(
        self, endpoint_id: EndpointId, start: datetime, end: datetime
    ) -> Sequence[EndpointMinute]:
        return [
            EndpointMinute(
                row.minute,
                row.request_count,
                row.count_5xx,
                row.count_4xx - row.count_401 - row.count_403,
                row.latency_p95_ms,
                row.latency_p99_ms,
            )
            for row in self._slice(self._metrics, start, end)
            if row.endpoint_id == endpoint_id
        ]

    async def first_contribution(
        self, subject: ContributionSubject, start: datetime, end: datetime
    ) -> datetime | None:
        rows: list[MetricRow] | list[ClientRow] | list[ClientRouteRow]
        if subject.kind not in {SubjectKind.CLIENT, SubjectKind.IP}:
            rows = self._slice(self._metrics, start, end)
        elif subject.endpoint_id is None:
            rows = self._slice(self._clients, start, end)
        else:
            rows = self._slice(self._routes, start, end)
        for row in rows:
            actor = getattr(row, "actor_kind", subject.kind), getattr(row, "actor_key", subject.key)
            endpoint_id = getattr(row, "endpoint_id", None)
            if (
                actor == (subject.kind, subject.key)
                and (subject.endpoint_id is None or endpoint_id == subject.endpoint_id)
                and getattr(row, subject.column) > 0
            ):
                return row.minute
        return None

    async def service_minutes(self, start: datetime, end: datetime) -> Mapping[datetime, int]:
        result: dict[datetime, int] = defaultdict(int)
        for row in self._slice(self._metrics, start, end):
            result[row.minute] += row.request_count
        return result


class MemoryStateStore:
    def __init__(self) -> None:
        self.detections: list[Detection] = []
        self.incidents: list[Incident] = []
        self._windows: dict[UUID, set[datetime]] = defaultdict(set)

    async def load(self, window_end: datetime) -> tuple[list[Detection], Incident | None]:
        incident = next((i for i in self.incidents if i.state is IncidentState.ACTIVE), None)
        recent = window_end - max(INCIDENT_WINDOW, EPISODE_GAP)
        found = [
            detection
            for detection in self.detections
            if detection.ended_at is None
            or detection.last_window_end >= recent
            or (incident is not None and detection.incident_id == incident.id)
        ]
        return found, incident

    async def seen_endpoints(self) -> frozenset[str]:
        return frozenset(d.dedup_key for d in self.detections if d.type is DetectionType.NEW_ENDPOINT)

    async def evidence_windows(self, detections: Sequence[Detection]) -> Mapping[UUID, set[datetime]]:
        return {detection.id: set(self._windows[detection.id]) for detection in detections}

    async def save(self, outcome: Outcome) -> None:
        """Existing objects have been changed in place, so only new ones have to be added."""
        self.detections += outcome.changes.created
        if outcome.incidents.opened is not None:
            self.incidents.append(outcome.incidents.opened)
        for detection_id, evidence in outcome.changes.evidence:
            self._windows[detection_id].add(evidence.window_end)
        for detection_id, window_end in outcome.changes.removed_evidence:
            self._windows[detection_id].discard(window_end)
