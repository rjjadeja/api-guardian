from __future__ import annotations

import math

from app.core.schemas import Severity
from app.detection import defaults as d
from app.detection.histogram import quantile
from app.detection.types import (
    Baseline,
    Candidate,
    DetectionType,
    EndpointId,
    EndpointWindow,
    Need,
    RollupWindow,
    ServiceContext,
    SubjectKind,
)
from app.detection.wording import title
from app.detection.zscore import robust_z, sigma_log

QUANTILES = {"p95": 0.95, "p99": 0.99}


def percentile(window: EndpointWindow, name: str) -> float:
    value = quantile(window.latency_hist, QUANTILES[name], window.latency_max_ms)
    return max(1.0, value or 0.0)


class LatencyDrift:
    type = DetectionType.LATENCY_DRIFT
    needs = frozenset({Need.ENDPOINTS_5M})
    window_minutes = 5
    consecutive = 2

    def run(self, service: ServiceContext, window: RollupWindow) -> list[Candidate]:
        found = []
        for endpoint_id in sorted(window.endpoints_5m[0]):
            for name in QUANTILES:
                baseline = service.baselines.endpoint(endpoint_id, f"ln_{name}_5m")
                if baseline and self._fires(service, window, endpoint_id, name, baseline):
                    current = window.endpoints_5m[0][endpoint_id]
                    found.append(self._report(service, current, name, baseline))
                    break
        return found

    def _fires(
        self,
        service: ServiceContext,
        window: RollupWindow,
        endpoint_id: EndpointId,
        name: str,
        baseline: Baseline,
    ) -> bool:
        threshold = service.thresholds[self.type]
        relative = threshold / d.THRESHOLDS[self.type].default
        usual = math.exp(baseline.median)
        for index in range(self.consecutive):
            aggregate = window.endpoints_5m[index].get(endpoint_id)
            if aggregate is None or aggregate.request_count < d.LATENCY_MIN_REQUESTS[name]:
                return False
            p = percentile(aggregate, name)
            z = robust_z(math.log(p), baseline.median, sigma_log(baseline.mad, aggregate.request_count))
            if (
                z < threshold * baseline.k
                or p < (1 + d.LATENCY_MIN_INCREASE * relative) * usual
                or p - usual < d.LATENCY_MIN_INCREASE_MS
            ):
                return False
        return True

    def _report(
        self, service: ServiceContext, aggregate: EndpointWindow, name: str, baseline: Baseline
    ) -> Candidate:
        threshold = service.thresholds[self.type]
        p, usual = percentile(aggregate, name), math.exp(baseline.median)
        sigma = sigma_log(baseline.mad, aggregate.request_count)
        margin = threshold * baseline.k * sigma
        if p >= d.LATENCY_HIGH_FACTOR * usual:
            severity = Severity.HIGH
        else:
            severity = Severity.MEDIUM if p >= d.LATENCY_MEDIUM_FACTOR * usual else Severity.LOW
        label = service.label(aggregate.endpoint_id)
        return Candidate(
            type=self.type,
            subject_kind=SubjectKind.ENDPOINT,
            subject_key=str(aggregate.endpoint_id),
            endpoint_id=aggregate.endpoint_id,
            severity=severity,
            title=title(f"Slow responses ({name}) on {label}"),
            metric=f"{name}_5m",
            unit="ms",
            observed=p,
            expected_low=math.exp(baseline.median - margin),
            expected_high=math.exp(baseline.median + margin),
            score=robust_z(math.log(p), baseline.median, sigma),
            threshold=threshold,
            baseline_scope=baseline.scope,
            window_minutes=self.window_minutes,
            rows=(
                {
                    "endpoint": label,
                    "request_count": aggregate.request_count,
                    "p95_ms": round(percentile(aggregate, "p95"), 1),
                    "p99_ms": round(percentile(aggregate, "p99"), 1),
                    "max_ms": round(aggregate.latency_max_ms, 1),
                },
            ),
        )
