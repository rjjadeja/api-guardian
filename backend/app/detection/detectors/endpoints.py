from __future__ import annotations

from datetime import datetime, timedelta

from app.core.schemas import Severity
from app.detection import defaults as d
from app.detection.types import (
    Candidate,
    DetectionType,
    Need,
    RollupWindow,
    ServiceContext,
    SubjectKind,
)
from app.detection.wording import title

DAY = timedelta(days=1)
CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class NewEndpoint:
    type = DetectionType.NEW_ENDPOINT
    needs = frozenset({Need.ENDPOINTS_15M})
    window_minutes = 15
    consecutive = 1

    def run(self, service: ServiceContext, window: RollupWindow) -> list[Candidate]:
        learned = service.learning_completed_at
        if learned is None:
            return []
        threshold = service.thresholds[self.type]
        oldest = max(learned, window.end - timedelta(hours=d.NEW_ENDPOINT_MAX_AGE_HOURS))
        found = []
        for endpoint_id, aggregate in sorted(window.endpoints_15m.items()):
            endpoint = service.endpoints.get(endpoint_id)
            requests = aggregate.request_count - aggregate.count_404
            if (
                endpoint is None
                or endpoint.is_synthetic
                or endpoint.is_documented
                or endpoint.first_seen_at < oldest
                or requests < threshold
            ):
                continue
            notable = endpoint.method in CHANGING_METHODS or aggregate.unauth_success_count > 0
            found.append(
                Candidate(
                    type=self.type,
                    subject_kind=SubjectKind.ENDPOINT,
                    subject_key=str(endpoint_id),
                    endpoint_id=endpoint_id,
                    severity=Severity.MEDIUM if notable else Severity.LOW,
                    title=title(f"New endpoint {endpoint.label}"),
                    metric="requests_15m",
                    unit="requests",
                    observed=requests,
                    expected_low=0.0,
                    expected_high=0.0,
                    threshold=threshold,
                    window_minutes=self.window_minutes,
                    rows=(
                        {
                            "endpoint": endpoint.label,
                            "request_count": aggregate.request_count,
                            "count_404": aggregate.count_404,
                            "unauth_success_count": aggregate.unauth_success_count,
                        },
                    ),
                )
            )
        return found


def gap_in_days(quiet_since: datetime, resumed_at: datetime) -> float:
    return (resumed_at - quiet_since) / DAY


class QuietEndpoint:
    type = DetectionType.QUIET_ENDPOINT
    needs = frozenset({Need.ACTIVE_DAYS})
    window_minutes = 5
    consecutive = 1

    def run(self, service: ServiceContext, window: RollupWindow) -> list[Candidate]:
        if service.learning_completed_at is None:
            return []
        threshold = service.thresholds[self.type]
        start = window.end - timedelta(minutes=self.window_minutes)
        found = []
        for endpoint_id, endpoint in sorted(service.endpoints.items()):
            since, resumed = endpoint.quiet_since, endpoint.resumed_at
            if since is None or resumed is None or endpoint.is_synthetic:
                continue
            days = gap_in_days(since, resumed)
            if not start <= resumed < window.end or days < threshold:
                continue
            # Older days are no longer stored, so only the recent part of a long gap can be checked.
            checked = min(days, d.QUIET_HISTORY_DAYS)
            active = window.active_days.get(endpoint_id, 0)
            if active < checked / 2:
                continue
            found.append(
                Candidate(
                    type=self.type,
                    subject_kind=SubjectKind.ENDPOINT,
                    subject_key=str(endpoint_id),
                    endpoint_id=endpoint_id,
                    severity=Severity.MEDIUM if endpoint.is_sensitive else Severity.LOW,
                    title=title(f"Traffic after a long silence on {endpoint.label}"),
                    metric="days_without_traffic",
                    unit="days",
                    observed=round(days, 2),
                    expected_low=0.0,
                    expected_high=threshold,
                    threshold=threshold,
                    window_minutes=self.window_minutes,
                    rows=(
                        {
                            "endpoint": endpoint.label,
                            "quiet_since": since.isoformat(),
                            "resumed_at": resumed.isoformat(),
                            "days_with_service_traffic": active,
                        },
                    ),
                )
            )
        return found
