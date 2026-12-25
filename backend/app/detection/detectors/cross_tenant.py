from __future__ import annotations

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

METRIC = "owners_15m"


class CrossTenantAccess:
    type = DetectionType.CROSS_TENANT_ACCESS
    needs = frozenset({Need.CLIENTS_15M})
    window_minutes = 15
    consecutive = 1

    def run(self, service: ServiceContext, window: RollupWindow) -> list[Candidate]:
        threshold = service.thresholds[self.type]
        found = []
        for client in window.clients_15m:
            if client.distinct_owners < threshold:
                continue
            baselines = service.baselines
            baseline = baselines.client(client.key, METRIC) or baselines.peers(METRIC)
            if baseline is None:
                continue
            limit = max(threshold * baseline.k, d.OWNERS_P99_FACTOR * max(baseline.p99, 1.0))
            if client.distinct_owners < limit:
                continue
            answered = client.success_count >= d.OWNERS_HIGH_SUCCESS * client.request_count
            found.append(
                Candidate(
                    type=self.type,
                    subject_kind=SubjectKind.CLIENT,
                    subject_key=client.key,
                    severity=Severity.HIGH if answered else Severity.MEDIUM,
                    title=title(f"Records of many owners read by client {client.key}"),
                    metric=METRIC,
                    unit="count",
                    observed=client.distinct_owners,
                    expected_low=0.0,
                    expected_high=limit,
                    threshold=threshold,
                    baseline_scope=baseline.scope,
                    window_minutes=self.window_minutes,
                    rows=(
                        {
                            "actor": client.key,
                            "request_count": client.request_count,
                            "success_count": client.success_count,
                            "distinct_owners": client.distinct_owners,
                        },
                    ),
                )
            )
        return sorted(found, key=lambda c: (-c.observed, c.subject_key))
