from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from app.core.pagination import Page
from app.core.schemas import EndpointRef, SubjectOut, TextSource
from app.recommendations.arithmetic import Confidence


class RecommendationOut(BaseModel):
    id: UUID
    subject: SubjectOut
    limit_per_minute: int
    burst: int
    p50_per_minute: float
    p995_per_minute: float
    max_per_minute: float
    headroom: float
    client_minutes: int
    distinct_clients: int
    days_covered: int
    affected_client_minutes: int
    confidence: Confidence
    explanation: str
    explanation_source: TextSource
    computed_at: datetime


class RecommendationPage(Page[RecommendationOut]):
    insufficient_data: list[EndpointRef]
