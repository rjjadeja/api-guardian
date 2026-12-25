from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.schemas import Input, SafeText, Severity, SubjectOut
from app.detection.types import DetectionType, Scope

DetectionStatus = Literal["OPEN", "ACKNOWLEDGED", "FALSE_POSITIVE", "RESOLVED"]


class DetectionOut(BaseModel):
    id: UUID
    service_id: UUID
    service_name: str
    incident_id: UUID | None
    type: DetectionType
    variant: Literal["", "5xx", "4xx", "delete", "write"]
    subject: SubjectOut
    severity: Severity
    status: DetectionStatus
    resolution_reason: Literal["USER", "LATE_DATA"] | None
    title: str
    metric: str
    unit: Literal["requests", "ratio", "ms", "count", "days", "score"]
    observed_value: float
    expected_low: float | None
    expected_high: float | None
    score: float | None
    threshold_value: float
    baseline_scope: Scope | None
    window_minutes: int
    onset_at: datetime
    detected_at: datetime
    last_window_end: datetime
    ended_at: datetime | None


class EvidenceOut(BaseModel):
    window_end: datetime
    observed: float
    expected_low: float | None
    expected_high: float | None
    score: float | None
    rows: list[dict[str, Any]]


class DetectionDetail(DetectionOut):
    triaged_by: str | None
    triaged_at: datetime | None
    triage_note: str | None
    evidence: list[EvidenceOut]


class DetectionUpdate(Input):
    status: DetectionStatus
    note: Annotated[SafeText, Field(max_length=1000)] | None = None


class DetectorOut(BaseModel):
    type: DetectionType
    state: Literal["ACTIVE", "INSUFFICIENT_DATA", "NOT_CONFIGURED"]
    unit: Literal["z", "requests", "count", "days", "score"]
    default_value: float
    manual_value: float | None
    effective_value: float
    minimum: float
    maximum: float
    false_positive_count: int


class DetectorUpdate(Input):
    manual_value: Annotated[float, Field(allow_inf_nan=False)] | None


class DetectorList(BaseModel):
    items: list[DetectorOut]


class DetectionTriageResult(BaseModel):
    detection: DetectionDetail
    detector: DetectorOut
