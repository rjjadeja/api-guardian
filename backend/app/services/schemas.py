from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, StringConstraints

from app.core.schemas import Environment, Input, Name, PartialInput, SafeText
from app.metrics.schemas import HealthSummary, Learning


class ServiceCreate(Input):
    name: Name
    environment: Environment = "production"


class ServiceUpdate(PartialInput):
    name: Name | None = None
    environment: Environment | None = None


class ServiceOut(BaseModel):
    id: UUID
    name: str
    environment: Environment
    public_ref: str
    created_at: datetime
    first_event_at: datetime | None
    last_event_at: datetime | None
    learning: Learning
    health: HealthSummary
    open_detections: int
    active_incident_id: UUID | None


class IngestKeyCreate(Input):
    name: Annotated[SafeText, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class IngestKeyOut(BaseModel):
    id: UUID
    name: str
    display_prefix: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class IngestKeyCreated(IngestKeyOut):
    key: str
