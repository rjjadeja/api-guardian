from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.schemas import Input
from app.detection.types import DetectionType, SubjectKind


class ScenarioLabel(BaseModel):
    type: DetectionType
    variant: str
    subject_kind: SubjectKind
    subject: str
    start: datetime
    end: datetime


class ScenarioOut(BaseModel):
    name: str
    title: str
    description: str
    duration_minutes: int
    expected_types: list[DetectionType]


class ScenarioList(BaseModel):
    items: list[ScenarioOut]


class ScenarioRunRequest(Input):
    seed: Annotated[int, Field(ge=0, le=2**31 - 1)] | None = None


class ScenarioRun(BaseModel):
    id: UUID
    scenario: str
    seed: int
    service_id: UUID
    state: Literal["RUNNING", "COMPLETED", "CANCELLED"]
    started_at: datetime
    ends_at: datetime
    expected: list[ScenarioLabel]
