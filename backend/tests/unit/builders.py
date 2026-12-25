"""Small windows, baselines and detections for tests of the pure rules."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from app.core.schemas import Severity
from app.detection.defaults import THRESHOLDS
from app.detection.episodes import Detection
from app.detection.histogram import BUCKETS, bucket_index
from app.detection.types import (
    ActorKey,
    ActorWindow,
    Baseline,
    DetectionType,
    EndpointInfo,
    EndpointWindow,
    FeatureDeviation,
    OwnerWindow,
    RollupWindow,
    RouteWindow,
    Scope,
    ServiceContext,
    SubjectKind,
)

END = datetime(2026, 1, 14, 12, 0, tzinfo=UTC)
LEARNED = END - timedelta(days=5)


def histogram(latency: float, requests: int) -> list[int]:
    counts = [0] * BUCKETS
    counts[bucket_index(latency)] = requests
    return counts


def traffic(
    endpoint_id: int = 1, requests: int = 200, latency: float = 40.0, **counts: int
) -> EndpointWindow:
    values = dict.fromkeys(
        ("count_4xx", "count_401", "count_403", "count_404", "count_5xx", "unauth_success_count"), 0
    )
    return EndpointWindow(
        endpoint_id=endpoint_id,
        request_count=requests,
        latency_max_ms=latency,
        latency_hist=histogram(latency, requests),
        **{**values, **counts},
    )


def actor(key: str = "client-1", kind: SubjectKind = SubjectKind.CLIENT, **counts: int) -> ActorWindow:
    names = (
        "request_count", "success_count", "error_count", "auth_failure_count", "write_count", "delete_count",
        "sensitive_write_count", "sensitive_delete_count", "distinct_endpoints", "distinct_owners",
        "seq_true", "seq_evaluated",
    )  # fmt: skip
    return ActorWindow(kind=kind, key=key, **{**dict.fromkeys(names, 0), **counts})


def owners(distinct: int, requests: int = 100, success: int = 100, key: str = "client-1") -> OwnerWindow:
    return OwnerWindow(key, requests, success, distinct)


def route(distinct: int, **changes: Any) -> RouteWindow:
    values: dict[str, Any] = {
        "kind": SubjectKind.CLIENT, "key": "client-1", "endpoint_id": 1, "request_count": distinct,
        "distinct_resources": distinct, "not_found_count": 0, "seq_true": 0, "seq_evaluated": 0,
    }  # fmt: skip
    return RouteWindow(**{**values, **changes})


def window(
    *endpoints: Sequence[EndpointWindow],
    actors: Sequence[Sequence[ActorWindow]] = ((), ()),
    covered_minutes: int = 10,
    **values: Any,
) -> RollupWindow:
    """`endpoints` holds one list per window end, the newest first."""
    by_actor: list[dict[ActorKey, ActorWindow]] = [{(a.kind, a.key): a for a in group} for group in actors]
    if "endpoints_15m" in values:
        values["endpoints_15m"] = {e.endpoint_id: e for e in values["endpoints_15m"]}
    return RollupWindow(
        end=END,
        endpoints_5m=[{e.endpoint_id: e for e in group} for group in endpoints] or [{}, {}],
        actors_5m=by_actor,
        covered=frozenset(END - timedelta(minutes=i) for i in range(1, covered_minutes + 1)),
        **values,
    )


def base(median: float, mad: float = 0.0, p99: float | None = None, k: float = 1.0) -> Baseline:
    return Baseline(median, mad, median if p99 is None else p99, 100, Scope.HOUR_OF_WEEK, k)


class Baselines:
    """Baselines by `(kind, key, metric)`."""

    def __init__(self, values: dict[tuple[str, str], Baseline]) -> None:
        self._values = values

    def service(self, metric: str) -> Baseline | None:
        return self._values.get(("service", metric))

    def endpoint(self, endpoint_id: int, metric: str) -> Baseline | None:
        return self._values.get((f"endpoint {endpoint_id}", metric))

    def client(self, key: str, metric: str) -> Baseline | None:
        return self._values.get((key, metric))

    def peers(self, metric: str) -> Baseline | None:
        return self._values.get(("peers", metric))


class Scores:
    """An outlier model with fixed scores."""

    def __init__(self, scores: dict[ActorWindow, float]) -> None:
        self._scores = scores

    def score(self, actors: Sequence[ActorWindow]) -> list[float]:
        return [self._scores.get(item, 0.0) for item in actors]

    def explain(self, actor: ActorWindow) -> list[FeatureDeviation]:
        return [FeatureDeviation("error_ratio", 0.5, 0.01, 9.0)]


def endpoint(
    endpoint_id: int = 1, method: str = "GET", path: str = "/invoices", **changes: Any
) -> EndpointInfo:
    values: dict[str, Any] = {"first_seen_at": END - timedelta(days=30), "last_seen_at": END, **changes}
    return EndpointInfo(endpoint_id, method, path, **values)


def context(
    baselines: dict[tuple[str, str], Baseline] | None = None,
    *endpoints: EndpointInfo,
    thresholds: dict[DetectionType, float] | None = None,
    **values: Any,
) -> ServiceContext:
    known = {item.id: item for item in endpoints or (endpoint(),)}
    limits = {name: spec.default for name, spec in THRESHOLDS.items()}
    return ServiceContext(
        endpoints=known,
        baselines=Baselines(baselines or {}),
        thresholds={**limits, **(thresholds or {})},
        **{"learning_completed_at": LEARNED, **values},
    )


def detection(type_: DetectionType = DetectionType.ERROR_SPIKE, **changes: Any) -> Detection:
    values: dict[str, Any] = {
        "id": uuid4(), "type": type_, "variant": "5xx" if type_ is DetectionType.ERROR_SPIKE else "",
        "subject_kind": SubjectKind.ENDPOINT, "subject_key": "1", "endpoint_id": 1,
        "severity": Severity.HIGH, "title": "High share of 5xx responses on GET /invoices flagged for review",
        "metric": "ratio_5xx_5m", "unit": "ratio", "observed_value": 0.5, "expected_low": 0.0,
        "expected_high": 0.06, "score": 40.0, "threshold_value": 6.0, "baseline_scope": Scope.HOUR_OF_WEEK,
        "window_minutes": 5, "onset_at": END - timedelta(minutes=5), "first_window_end": END,
        "last_window_end": END, "detected_at": END + timedelta(seconds=20),
    }  # fmt: skip
    values |= changes
    values.setdefault(
        "dedup_key",
        "|".join([type_, values["variant"], values["subject_kind"], values["subject_key"],
                  str(values["endpoint_id"] or "")]),
    )  # fmt: skip
    return Detection(**values)
