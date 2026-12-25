"""Incident as the correlator sees it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from app.core.schemas import Severity


class IncidentState(StrEnum):
    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"
    DISMISSED = "DISMISSED"


class EntryKind(StrEnum):
    """In the order in which entries with the same time are shown."""

    TRAFFIC_CHANGE = "TRAFFIC_CHANGE"
    FIRST_DEGRADATION = "FIRST_DEGRADATION"
    DEGRADATION = "DEGRADATION"
    DETECTION = "DETECTION"
    RECOVERY = "RECOVERY"
    CLOSED = "CLOSED"


@dataclass(frozen=True)
class TimelineEntry:
    id: str
    at: datetime
    kind: EntryKind
    title: str
    detail: str
    detection_id: UUID | None = None
    endpoint_id: int | None = None
    severity: Severity | None = None


@dataclass
class Incident:
    id: UUID
    title: str
    severity: Severity
    state: IncidentState
    started_at: datetime
    last_activity_at: datetime
    closed_at: datetime | None = None
    first_degraded_endpoint_id: int | None = None
    timeline: Sequence[TimelineEntry] = field(default_factory=list)
