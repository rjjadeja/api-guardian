from __future__ import annotations

from app.core.schemas import Severity
from app.detection import defaults as d
from app.detection.types import (
    Baseline,
    Candidate,
    DetectionType,
    EndpointId,
    Need,
    RollupWindow,
    ServiceContext,
    SubjectKind,
)
from app.detection.wording import title
from app.detection.zscore import robust_z, sigma_count

METRIC = "requests_5m"


def _requests(window: RollupWindow, endpoint_id: EndpointId | None, index: int) -> int:
    if endpoint_id is None:
        return window.service_requests(index)
    aggregate = window.endpoints_5m[index].get(endpoint_id)
    return aggregate.request_count if aggregate else 0


def _candidate(
    service: ServiceContext,
    window: RollupWindow,
    detection_type: DetectionType,
    endpoint_id: EndpointId | None,
    baseline: Baseline,
    severity: Severity,
) -> Candidate:
    threshold = service.thresholds[detection_type]
    observed = _requests(window, endpoint_id, 0)
    sigma = sigma_count(baseline.median, baseline.mad)
    margin = threshold * baseline.k * sigma
    expected_high = baseline.median + margin
    if detection_type is DetectionType.TRAFFIC_SPIKE:
        expected_high = max(expected_high, d.SPIKE_P99_FACTOR * baseline.p99)
    where = "the service" if endpoint_id is None else service.label(endpoint_id)
    direction = "above" if detection_type is DetectionType.TRAFFIC_SPIKE else "below"
    top = sorted(window.endpoints_5m[0].values(), key=lambda e: (-e.request_count, e.endpoint_id))
    return Candidate(
        type=detection_type,
        subject_kind=SubjectKind.SERVICE if endpoint_id is None else SubjectKind.ENDPOINT,
        subject_key="" if endpoint_id is None else str(endpoint_id),
        endpoint_id=endpoint_id,
        severity=severity,
        title=title(f"Traffic {direction} the usual level on {where}"),
        metric=METRIC,
        unit="requests",
        observed=observed,
        expected_low=max(0.0, baseline.median - margin),
        expected_high=expected_high,
        score=robust_z(observed, baseline.median, sigma),
        threshold=threshold,
        baseline_scope=baseline.scope,
        window_minutes=5,
        rows=tuple(
            {
                "endpoint": service.label(e.endpoint_id),
                "request_count": e.request_count,
                "count_5xx": e.count_5xx,
            }
            for e in top
            if endpoint_id in (None, e.endpoint_id)
        )[:20],
    )


class TrafficSpike:
    type = DetectionType.TRAFFIC_SPIKE
    needs = frozenset({Need.ENDPOINTS_5M})
    window_minutes = 5
    consecutive = 2

    def run(self, service: ServiceContext, window: RollupWindow) -> list[Candidate]:
        baseline = service.baselines.service(METRIC)
        if baseline and self._fires(service, window, None, baseline):
            return [self._report(service, window, None, baseline)]
        found = []
        for endpoint_id in window.endpoints_5m[0]:
            own = service.baselines.endpoint(endpoint_id, METRIC)
            if own and self._fires(service, window, endpoint_id, own):
                found.append(self._report(service, window, endpoint_id, own))
        found.sort(key=lambda c: (-(c.score or 0.0), c.endpoint_id or 0))
        return found[: d.MAX_ENDPOINTS_REPORTED]

    def _fires(
        self,
        service: ServiceContext,
        window: RollupWindow,
        endpoint_id: EndpointId | None,
        baseline: Baseline,
    ) -> bool:
        threshold = service.thresholds[self.type]
        relative = threshold / d.THRESHOLDS[self.type].default
        sigma = sigma_count(baseline.median, baseline.mad)
        for index in range(self.consecutive):
            x = _requests(window, endpoint_id, index)
            if (
                x < d.SPIKE_MIN_REQUESTS
                or x < (1 + relative) * baseline.median
                or x < d.SPIKE_P99_FACTOR * baseline.p99
                or robust_z(x, baseline.median, sigma) < threshold * baseline.k
            ):
                return False
        return True

    def _report(
        self,
        service: ServiceContext,
        window: RollupWindow,
        endpoint_id: EndpointId | None,
        baseline: Baseline,
    ) -> Candidate:
        x = _requests(window, endpoint_id, 0)
        severity = Severity.LOW if x < d.SPIKE_MEDIUM_FACTOR * baseline.median else Severity.MEDIUM
        return _candidate(service, window, self.type, endpoint_id, baseline, severity)


class TrafficDrop:
    type = DetectionType.TRAFFIC_DROP
    needs = frozenset({Need.ENDPOINTS_5M, Need.COVERAGE})
    window_minutes = 5
    consecutive = 2

    def run(self, service: ServiceContext, window: RollupWindow) -> list[Candidate]:
        if not window.platform_covered(d.DROP_COVERED_MINUTES):
            return []
        baseline = service.baselines.service(METRIC)
        if baseline and self._fires(service, window, None, baseline):
            return [self._report(service, window, None, baseline)]
        found = []
        for endpoint_id in service.endpoints:
            own = service.baselines.endpoint(endpoint_id, METRIC)
            if own and self._fires(service, window, endpoint_id, own):
                found.append(self._report(service, window, endpoint_id, own))
        found.sort(key=lambda c: (c.score or 0.0, c.endpoint_id or 0))
        return found[: d.MAX_ENDPOINTS_REPORTED]

    def _fires(
        self,
        service: ServiceContext,
        window: RollupWindow,
        endpoint_id: EndpointId | None,
        baseline: Baseline,
    ) -> bool:
        median = baseline.median
        if median < d.DROP_NEAR_TOTAL_MIN_MEDIAN:
            return False
        threshold = service.thresholds[self.type]
        sigma = sigma_count(median, baseline.mad)
        for index in range(self.consecutive):
            x = _requests(window, endpoint_id, index)
            z = robust_z(x, median, sigma)
            enough = median >= d.DROP_MIN_MEDIAN
            clear = enough and z <= -threshold * baseline.k and x <= d.DROP_SHARE * median
            near_total = x <= d.DROP_NEAR_TOTAL_SHARE * median and z <= -d.DROP_NEAR_TOTAL_Z * threshold
            if not (clear or near_total):
                return False
        return True

    def _report(
        self,
        service: ServiceContext,
        window: RollupWindow,
        endpoint_id: EndpointId | None,
        baseline: Baseline,
    ) -> Candidate:
        near_total = _requests(window, endpoint_id, 0) <= d.DROP_NEAR_TOTAL_SHARE * baseline.median
        severity = Severity.HIGH if near_total else Severity.MEDIUM
        return _candidate(service, window, self.type, endpoint_id, baseline, severity)
