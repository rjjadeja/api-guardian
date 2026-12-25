"""Access to rollups as the detection engine sees it."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.detection.types import DetectionType, EndpointId, EndpointInfo, RollupWindow, SubjectKind


@dataclass(frozen=True)
class EndpointMinute:
    """One minute of one endpoint, used to find the start of a degradation."""

    minute: datetime
    request_count: int
    count_5xx: int
    count_4xx: int  # without 401 and 403
    p95_ms: float
    p99_ms: float


class RollupStore(Protocol):
    async def window(self, end: datetime, endpoints: Mapping[EndpointId, EndpointInfo]) -> RollupWindow:
        """Aggregates for the window end `end` and the one before it."""

    async def endpoint_minutes(
        self, endpoint_id: EndpointId, start: datetime, end: datetime
    ) -> Sequence[EndpointMinute]:
        """Minutes with traffic in `[start, end)`, oldest first."""

    async def first_contribution(
        self, subject: ContributionSubject, start: datetime, end: datetime
    ) -> datetime | None:
        """First minute in `[start, end)` in which the subject had an event that counts for the rule."""

    async def service_minutes(self, start: datetime, end: datetime) -> Mapping[datetime, int]:
        """Requests of the service per minute in `[start, end)`."""


@dataclass(frozen=True)
class ContributionSubject:
    type: DetectionType
    variant: str
    kind: SubjectKind
    key: str
    endpoint_id: EndpointId | None

    @property
    def column(self) -> str:
        """Rollup column that has to be positive for a minute to contribute."""
        if self.type is DetectionType.AUTH_FAILURE_BURST:
            return "auth_failure_count"
        if self.type is DetectionType.DESTRUCTIVE_BURST:
            return f"{self.variant}_count"
        if self.type is DetectionType.CROSS_TENANT_ACCESS:
            return "distinct_owners"
        if self.type is DetectionType.UNAUTHENTICATED_SUCCESS:
            return "unauth_success_count"
        return "request_count"
