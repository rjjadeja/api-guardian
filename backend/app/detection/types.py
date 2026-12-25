"""Vocabulary of the detection engine."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol

from app.core.schemas import Severity

type EndpointId = int


class DetectionType(StrEnum):
    TRAFFIC_SPIKE = "TRAFFIC_SPIKE"
    TRAFFIC_DROP = "TRAFFIC_DROP"
    ERROR_SPIKE = "ERROR_SPIKE"
    LATENCY_DRIFT = "LATENCY_DRIFT"
    AUTH_FAILURE_BURST = "AUTH_FAILURE_BURST"
    DESTRUCTIVE_BURST = "DESTRUCTIVE_BURST"
    CROSS_TENANT_ACCESS = "CROSS_TENANT_ACCESS"
    ENUMERATION = "ENUMERATION"
    UNAUTHENTICATED_SUCCESS = "UNAUTHENTICATED_SUCCESS"
    NEW_ENDPOINT = "NEW_ENDPOINT"
    QUIET_ENDPOINT = "QUIET_ENDPOINT"
    BEHAVIOURAL_OUTLIER = "BEHAVIOURAL_OUTLIER"


class SubjectKind(StrEnum):
    SERVICE = "SERVICE"
    ENDPOINT = "ENDPOINT"
    CLIENT = "CLIENT"
    IP = "IP"


class Scope(StrEnum):
    HOUR_OF_WEEK = "HOUR_OF_WEEK"
    HOUR_OF_DAY = "HOUR_OF_DAY"
    ALL = "ALL"


class Need(StrEnum):
    """Aggregates that a detector reads."""

    ENDPOINTS_5M = "ENDPOINTS_5M"
    ENDPOINTS_15M = "ENDPOINTS_15M"
    ACTORS_5M = "ACTORS_5M"
    CLIENTS_15M = "CLIENTS_15M"
    ROUTES_5M = "ROUTES_5M"
    ACTIVE_DAYS = "ACTIVE_DAYS"
    COVERAGE = "COVERAGE"


@dataclass(frozen=True)
class EndpointInfo:
    id: EndpointId
    method: str
    route: str
    first_seen_at: datetime
    last_seen_at: datetime
    quiet_since: datetime | None = None
    resumed_at: datetime | None = None
    is_sensitive: bool = False
    is_documented: bool = False
    is_public: bool = False
    auth_expectation: str = "UNKNOWN"

    @property
    def label(self) -> str:
        return f"{self.method} {self.route}"

    @property
    def is_synthetic(self) -> bool:
        """Collective entries for unknown and surplus routes."""
        return self.route in {"__unmatched__", "__other__"}


@dataclass(frozen=True)
class Baseline:
    median: float
    mad: float
    p99: float
    sample_count: int
    scope: Scope
    k: float


class BaselineLookup(Protocol):
    def service(self, metric: str) -> Baseline | None: ...

    def endpoint(self, endpoint_id: EndpointId, metric: str) -> Baseline | None: ...

    def client(self, key: str, metric: str) -> Baseline | None: ...

    def peers(self, metric: str) -> Baseline | None: ...


@dataclass(frozen=True)
class FeatureDeviation:
    feature: str
    value: float
    usual: float
    z: float


class OutlierScorer(Protocol):
    def score(self, actors: Sequence[ActorWindow]) -> list[float]: ...

    def explain(self, actor: ActorWindow) -> list[FeatureDeviation]: ...


@dataclass(frozen=True)
class EndpointWindow:
    endpoint_id: EndpointId
    request_count: int
    count_4xx: int
    count_401: int
    count_403: int
    count_404: int
    count_5xx: int
    unauth_success_count: int
    latency_max_ms: float
    latency_hist: Sequence[int]


@dataclass(frozen=True)
class ActorWindow:
    kind: SubjectKind
    key: str
    request_count: int
    success_count: int
    error_count: int
    auth_failure_count: int
    write_count: int
    delete_count: int
    sensitive_write_count: int
    sensitive_delete_count: int
    distinct_endpoints: int
    distinct_owners: int
    seq_true: int
    seq_evaluated: int


@dataclass(frozen=True)
class OwnerWindow:
    key: str
    request_count: int
    success_count: int
    distinct_owners: int


@dataclass(frozen=True)
class RouteWindow:
    kind: SubjectKind
    key: str
    endpoint_id: EndpointId
    request_count: int
    distinct_resources: int
    not_found_count: int
    seq_true: int
    seq_evaluated: int


type ActorKey = tuple[SubjectKind, str]


@dataclass(frozen=True)
class RollupWindow:
    """Aggregates for the window end `end` and the ends before it.

    Lists over window ends start with `end` itself, then `end - 1 min` and so on.
    """

    end: datetime
    endpoints_5m: Sequence[Mapping[EndpointId, EndpointWindow]] = ()
    endpoints_15m: Mapping[EndpointId, EndpointWindow] = field(default_factory=dict)
    actors_5m: Sequence[Mapping[ActorKey, ActorWindow]] = ()
    clients_15m: Sequence[OwnerWindow] = ()
    routes_5m: Sequence[RouteWindow] = ()
    active_days: Mapping[EndpointId, int] = field(default_factory=dict)
    covered: frozenset[datetime] = frozenset()

    def platform_covered(self, minutes: int) -> bool:
        return all(self.end - timedelta(minutes=i) in self.covered for i in range(1, minutes + 1))

    def service_requests(self, index: int) -> int:
        return sum(window.request_count for window in self.endpoints_5m[index].values())


@dataclass(frozen=True)
class ServiceContext:
    """What the detectors know about a service besides the window."""

    endpoints: Mapping[EndpointId, EndpointInfo]
    baselines: BaselineLookup
    thresholds: Mapping[DetectionType, float]
    model: OutlierScorer | None = None
    learning_completed_at: datetime | None = None

    def label(self, endpoint_id: EndpointId) -> str:
        endpoint = self.endpoints.get(endpoint_id)
        return endpoint.label if endpoint else f"endpoint {endpoint_id}"


@dataclass(frozen=True)
class Candidate:
    """One rule that is satisfied in one window."""

    type: DetectionType
    subject_kind: SubjectKind
    severity: Severity
    title: str
    metric: str
    unit: str
    observed: float
    threshold: float
    window_minutes: int
    subject_key: str = ""
    endpoint_id: EndpointId | None = None
    variant: str = ""
    expected_low: float | None = None
    expected_high: float | None = None
    score: float | None = None
    baseline_scope: Scope | None = None
    rows: tuple[Mapping[str, Any], ...] = ()

    @property
    def dedup_key(self) -> str:
        endpoint = "" if self.endpoint_id is None else str(self.endpoint_id)
        return "|".join([self.type, self.variant, self.subject_kind, self.subject_key, endpoint])


class Detector(Protocol):
    type: DetectionType
    needs: frozenset[Need]
    window_minutes: int
    consecutive: int

    def run(self, service: ServiceContext, window: RollupWindow) -> list[Candidate]: ...
