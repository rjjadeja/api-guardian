from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.ai.provider import FailureReason
from app.core.schemas import Input, TextSource

EvidenceIds = Annotated[
    list[Annotated[str, StringConstraints(pattern=r"^E[0-9]+$")]], Field(min_length=1, max_length=40)
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ReportStatement(Strict):
    text: Annotated[str, Field(min_length=1, max_length=400)]
    evidence_ids: EvidenceIds


class LikelyCause(Strict):
    rank: Annotated[int, Field(ge=1, le=4)]
    cause: Annotated[str, Field(min_length=1, max_length=200)]
    reasoning: Annotated[str, Field(min_length=1, max_length=500)]
    confidence: Literal["LOW", "MEDIUM", "HIGH"]
    evidence_ids: EvidenceIds


class ReportContent(Strict):
    summary: Annotated[str, Field(min_length=1, max_length=600)]
    what_happened: Annotated[list[ReportStatement], Field(min_length=1, max_length=6)]
    evidence_shows: Annotated[list[ReportStatement], Field(min_length=1, max_length=6)]
    likely_causes: Annotated[list[LikelyCause], Field(min_length=1, max_length=4)]
    next_checks: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=300)]], Field(min_length=1, max_length=6)
    ]


class ReportEvidence(BaseModel):
    id: str
    at: datetime
    kind: str
    subject: str
    metric: str | None = None
    observed: float | None = None
    expected_low: float | None = None
    expected_high: float | None = None
    unit: str | None = None
    text: str


class ReportOut(BaseModel):
    id: UUID
    incident_id: UUID
    source: TextSource
    fallback_reason: FailureReason | None
    provider: str | None
    model: str | None
    generated_at: datetime
    outdated: bool
    content: ReportContent
    evidence: list[ReportEvidence]


class ReportRequest(Input):
    regenerate: bool = False
