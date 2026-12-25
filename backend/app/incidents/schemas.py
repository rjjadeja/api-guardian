from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from app.ai.schemas import ReportOut
from app.core.schemas import EndpointRef, Severity
from app.detection.schemas import DetectionOut
from app.incidents.model import EntryKind, IncidentState


class IncidentOut(BaseModel):
    id: UUID
    number: int
    service_id: UUID
    service_name: str
    title: str
    severity: Severity
    state: IncidentState
    started_at: datetime
    last_activity_at: datetime
    closed_at: datetime | None
    detection_count: int
    first_degraded_endpoint: EndpointRef | None
    has_report: bool


class TimelineEntryOut(BaseModel):
    id: str
    at: datetime
    kind: EntryKind
    title: str
    detail: str
    detection_id: UUID | None
    endpoint_id: int | None
    severity: Severity | None


class IncidentDetail(IncidentOut):
    timeline: list[TimelineEntryOut]
    detections: list[DetectionOut]
    report: ReportOut | None
