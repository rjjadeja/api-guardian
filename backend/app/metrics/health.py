"""Health score of a service; pure arithmetic."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core.schemas import Severity
from app.detection.histogram import merge, quantile
from app.metrics.schemas import (
    HealthLabel,
    HealthState,
    HealthSummary,
    LatencyPercentiles,
    Penalties,
)

WINDOW_MINUTES = 5
SILENCE = timedelta(minutes=10)
INCIDENT_PENALTY = {Severity.CRITICAL: 20, Severity.HIGH: 15, Severity.MEDIUM: 8, Severity.LOW: 3}


@dataclass(frozen=True)
class EndpointWindow:
    """Aggregates of one endpoint in the health window."""

    endpoint_id: int
    method: str
    route: str
    request_count: int
    count_5xx: int
    latency_hist: Sequence[int]
    latency_max_ms: float
    baseline_ln_p95: float | None


def percentiles(histogram: Sequence[int], maximum: float) -> LatencyPercentiles:
    p50, p95, p99 = (quantile(histogram, q, maximum) for q in (0.5, 0.95, 0.99))
    return LatencyPercentiles(p50_ms=p50, p95_ms=p95, p99_ms=p99)


def service_state(
    first_event_at: datetime | None, last_event_at: datetime | None, now: datetime
) -> HealthState:
    if first_event_at is None or last_event_at is None:
        return "WAITING_FOR_DATA"
    return "NO_RECENT_DATA" if now - last_event_at > SILENCE else "OK"


def reference_p95(windows: Sequence[EndpointWindow]) -> float | None:
    """Request weighted mean of the usual p95 of the endpoints; a level, not a percentile."""
    known = [w for w in windows if w.baseline_ln_p95 is not None and w.request_count > 0]
    weight = sum(w.request_count for w in known)
    if weight == 0:
        return None
    return sum(w.request_count * math.exp(w.baseline_ln_p95 or 0.0) for w in known) / weight


def penalties(
    error_ratio: float | None, p95: float | None, reference: float | None, incident: Severity | None
) -> Penalties:
    errors = 50 * min(1.0, (error_ratio or 0.0) / 0.10)
    latency = 0.0
    if p95 is not None and reference:
        latency = 30 * min(1.0, max(0.0, (p95 / reference - 1) / 3))
    return Penalties(errors=errors, latency=latency, incident=INCIDENT_PENALTY[incident] if incident else 0)


def label_of(score: int) -> HealthLabel:
    if score >= 90:
        return "HEALTHY"
    return "DEGRADED" if score >= 70 else "UNHEALTHY"


def summarise(
    state: HealthState, windows: Sequence[EndpointWindow], incident: Severity | None
) -> tuple[HealthSummary, LatencyPercentiles, Penalties]:
    requests = sum(w.request_count for w in windows)
    error_ratio = sum(w.count_5xx for w in windows) / requests if requests else None
    maximum = max((w.latency_max_ms for w in windows), default=0.0)
    latency = percentiles(merge(w.latency_hist for w in windows), maximum)
    parts = penalties(error_ratio, latency.p95_ms, reference_p95(windows), incident)
    score = max(0, round(100 - parts.errors - parts.latency - parts.incident)) if state == "OK" else None
    summary = HealthSummary(
        state=state,
        score=score,
        label=None if score is None else label_of(score),
        requests_per_minute=requests / WINDOW_MINUTES,
        error_ratio=error_ratio,
        p95_ms=latency.p95_ms,
    )
    return summary, latency, parts
