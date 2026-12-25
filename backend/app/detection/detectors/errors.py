from __future__ import annotations

from typing import ClassVar

from app.core.schemas import Severity
from app.detection import defaults as d
from app.detection.types import (
    Baseline,
    Candidate,
    DetectionType,
    EndpointWindow,
    Need,
    RollupWindow,
    ServiceContext,
    SubjectKind,
)
from app.detection.wording import title
from app.detection.zscore import robust_z, sigma_ratio


def error_count(window: EndpointWindow, variant: str) -> int:
    """401 and 403 belong to the authentication detector."""
    if variant == "5xx":
        return window.count_5xx
    return window.count_4xx - window.count_401 - window.count_403


def _severity(variant: str, ratio: float, requests: int) -> Severity:
    if variant == "4xx":
        return Severity.MEDIUM if ratio >= d.ERROR_CRITICAL_SHARE else Severity.LOW
    if ratio >= d.ERROR_CRITICAL_SHARE and requests >= d.ERROR_CRITICAL_REQUESTS:
        return Severity.CRITICAL
    return Severity.HIGH if ratio >= d.ERROR_HIGH_SHARE else Severity.MEDIUM


class ErrorSpike:
    type = DetectionType.ERROR_SPIKE
    needs = frozenset({Need.ENDPOINTS_5M})
    window_minutes = 5
    consecutive = 2
    windows_needed: ClassVar = {"5xx": 1, "4xx": 2}

    def run(self, service: ServiceContext, window: RollupWindow) -> list[Candidate]:
        found = []
        for endpoint_id, current in sorted(window.endpoints_5m[0].items()):
            for variant, needed in self.windows_needed.items():
                baseline = service.baselines.endpoint(endpoint_id, f"ratio_{variant}_5m")
                if baseline is None:
                    continue
                aggregates = [window.endpoints_5m[index].get(endpoint_id) for index in range(needed)]
                if all(a and self._fires(service, a, variant, baseline) for a in aggregates):
                    found.append(self._report(service, current, variant, baseline))
        return found

    def _fires(
        self, service: ServiceContext, aggregate: EndpointWindow, variant: str, baseline: Baseline
    ) -> bool:
        threshold = service.thresholds[self.type]
        relative = threshold / d.THRESHOLDS[self.type].default
        errors, requests = error_count(aggregate, variant), aggregate.request_count
        if requests < d.ERROR_MIN_REQUESTS or errors < d.ERROR_MIN_ERRORS:
            return False
        ratio = errors / requests
        z = robust_z(ratio, baseline.median, sigma_ratio(baseline.median, baseline.mad, requests))
        increase = d.ERROR_MIN_INCREASE[variant] * relative
        return z >= threshold * baseline.k and ratio - baseline.median >= increase

    def _report(
        self, service: ServiceContext, aggregate: EndpointWindow, variant: str, baseline: Baseline
    ) -> Candidate:
        threshold = service.thresholds[self.type]
        requests = aggregate.request_count
        ratio = error_count(aggregate, variant) / requests
        sigma = sigma_ratio(baseline.median, baseline.mad, requests)
        margin = threshold * baseline.k * sigma
        label = service.label(aggregate.endpoint_id)
        return Candidate(
            type=self.type,
            variant=variant,
            subject_kind=SubjectKind.ENDPOINT,
            subject_key=str(aggregate.endpoint_id),
            endpoint_id=aggregate.endpoint_id,
            severity=_severity(variant, ratio, requests),
            title=title(f"High share of {variant} responses on {label}"),
            metric=f"ratio_{variant}_5m",
            unit="ratio",
            observed=ratio,
            expected_low=max(0.0, baseline.median - margin),
            expected_high=min(1.0, baseline.median + margin),
            score=robust_z(ratio, baseline.median, sigma),
            threshold=threshold,
            baseline_scope=baseline.scope,
            window_minutes=self.window_minutes,
            rows=(
                {
                    "endpoint": label,
                    "request_count": requests,
                    "count_4xx": aggregate.count_4xx,
                    "count_404": aggregate.count_404,
                    "count_5xx": aggregate.count_5xx,
                },
            ),
        )
