from __future__ import annotations

from app.core.schemas import Severity
from app.detection import defaults as d
from app.detection.types import (
    ActorKey,
    Candidate,
    DetectionType,
    Need,
    RollupWindow,
    RouteWindow,
    ServiceContext,
    SubjectKind,
)
from app.detection.wording import title

METRIC = "resources_5m"


class Enumeration:
    type = DetectionType.ENUMERATION
    needs = frozenset({Need.ROUTES_5M})
    window_minutes = 5
    consecutive = 1

    def run(self, service: ServiceContext, window: RollupWindow) -> list[Candidate]:
        largest: dict[ActorKey, tuple[RouteWindow, Candidate]] = {}
        for route in sorted(window.routes_5m, key=lambda r: (-r.distinct_resources, r.endpoint_id)):
            if (route.kind, route.key) in largest:
                continue
            if candidate := self._judge(service, route):
                largest[route.kind, route.key] = (route, candidate)
        return [candidate for _, candidate in largest.values()]

    def _judge(self, service: ServiceContext, route: RouteWindow) -> Candidate | None:
        threshold = service.thresholds[self.type]
        distinct = route.distinct_resources
        own = service.baselines.client(route.key, METRIC) if route.kind is SubjectKind.CLIENT else None
        limit = max(threshold, d.ENUMERATION_P99_FACTOR * own.p99) if own else threshold
        if distinct < limit:
            return None
        evaluated = route.seq_evaluated
        sequential = route.seq_true / evaluated if evaluated >= d.ENUMERATION_MIN_EVALUATED else 0.0
        not_found = route.not_found_count / route.request_count
        is_sequential = sequential >= d.ENUMERATION_SEQUENTIAL
        is_missing = not_found >= d.ENUMERATION_NOT_FOUND
        if not (is_sequential or is_missing):
            return None
        endpoint = service.endpoints.get(route.endpoint_id)
        severe = (
            (is_sequential and is_missing)
            or distinct >= d.ENUMERATION_HIGH_RESOURCES
            or (endpoint is not None and endpoint.is_sensitive)
        )
        who = "client" if route.kind is SubjectKind.CLIENT else "address"
        label = service.label(route.endpoint_id)
        return Candidate(
            type=self.type,
            subject_kind=route.kind,
            subject_key=route.key,
            endpoint_id=route.endpoint_id,
            severity=Severity.HIGH if severe else Severity.MEDIUM,
            title=title(f"Many different records of {label} requested by {who} {route.key}"),
            metric=METRIC,
            unit="count",
            observed=distinct,
            expected_low=0.0,
            expected_high=limit,
            threshold=threshold,
            baseline_scope=own.scope if own else None,
            window_minutes=self.window_minutes,
            rows=(
                {
                    "actor": route.key,
                    "endpoint": label,
                    "request_count": route.request_count,
                    "distinct_resources": distinct,
                    "sequential_ratio": round(sequential, 3),
                    "not_found_ratio": round(not_found, 3),
                },
            ),
        )
