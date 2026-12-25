from __future__ import annotations

from app.core.schemas import Severity
from app.detection.types import (
    Candidate,
    DetectionType,
    EndpointInfo,
    Need,
    RollupWindow,
    ServiceContext,
    SubjectKind,
)
from app.detection.wording import title


class UnauthenticatedSuccess:
    type = DetectionType.UNAUTHENTICATED_SUCCESS
    needs = frozenset({Need.ENDPOINTS_15M})
    window_minutes = 15
    consecutive = 1

    def run(self, service: ServiceContext, window: RollupWindow) -> list[Candidate]:
        threshold = service.thresholds[self.type]
        found = []
        for endpoint_id, aggregate in sorted(window.endpoints_15m.items()):
            endpoint = service.endpoints.get(endpoint_id)
            count = aggregate.unauth_success_count
            if endpoint is None or endpoint.is_public or count < threshold:
                continue
            severity = self._severity(service, endpoint)
            if severity is None:
                continue
            found.append(
                Candidate(
                    type=self.type,
                    subject_kind=SubjectKind.ENDPOINT,
                    subject_key=str(endpoint_id),
                    endpoint_id=endpoint_id,
                    severity=severity,
                    title=title(f"Successful responses without credentials on {endpoint.label}"),
                    metric="unauth_success_15m",
                    unit="count",
                    observed=count,
                    expected_low=0.0,
                    expected_high=threshold,
                    threshold=threshold,
                    window_minutes=self.window_minutes,
                    rows=(
                        {
                            "endpoint": endpoint.label,
                            "request_count": aggregate.request_count,
                            "unauth_success_count": count,
                            "auth_expectation": endpoint.auth_expectation,
                        },
                    ),
                )
            )
        return found

    def _severity(self, service: ServiceContext, endpoint: EndpointInfo) -> Severity | None:
        if endpoint.auth_expectation == "REQUIRED":
            return Severity.HIGH
        learned = service.learning_completed_at
        if endpoint.auth_expectation == "UNKNOWN" and learned and endpoint.first_seen_at >= learned:
            return Severity.MEDIUM
        return None
