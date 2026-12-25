from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.schemas import HttpMethod

HealthState = Literal["WAITING_FOR_DATA", "NO_RECENT_DATA", "OK"]
HealthLabel = Literal["HEALTHY", "DEGRADED", "UNHEALTHY"]


class HealthSummary(BaseModel):
    state: HealthState
    score: int | None
    label: HealthLabel | None
    requests_per_minute: float
    error_ratio: float | None
    p95_ms: float | None


class Learning(BaseModel):
    complete: bool
    completed_at: datetime | None
    first_event_at: datetime | None
    estimated_completion_at: datetime | None
    requests_seen: int
    requests_needed: int


class LatencyPercentiles(BaseModel):
    p50_ms: float | None
    p95_ms: float | None
    p99_ms: float | None


class Penalties(BaseModel):
    errors: float
    latency: float
    incident: float


class EndpointHealth(BaseModel):
    endpoint_id: int
    method: HttpMethod
    route: str
    requests_per_minute: float
    error_ratio: float | None
    latency: LatencyPercentiles


class ServiceHealth(BaseModel):
    service_id: UUID
    window_start: datetime
    window_end: datetime
    summary: HealthSummary
    latency: LatencyPercentiles
    penalties: Penalties
    learning: Learning
    endpoints: list[EndpointHealth]


class MetricPoint(BaseModel):
    ts: datetime
    covered: bool
    request_count: int = 0
    count_2xx: int = 0
    count_3xx: int = 0
    count_4xx: int = 0
    count_5xx: int = 0
    auth_failure_count: int = 0
    p50_ms: float | None = None
    p95_ms: float | None = None
    p99_ms: float | None = None


class MetricSeries(BaseModel):
    service_id: UUID
    endpoint_id: int | None
    from_: datetime = Field(serialization_alias="from")
    to: datetime
    step: int
    points: list[MetricPoint]
