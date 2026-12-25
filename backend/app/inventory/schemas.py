from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.core.schemas import HttpMethod, PartialInput

EndpointFlag = Literal["exposed", "new", "quiet", "sensitive", "undocumented"]
EndpointSort = Literal["route", "-last_seen_at", "-requests_24h"]


class EndpointOut(BaseModel):
    id: int
    service_id: UUID
    method: HttpMethod
    route: str
    first_seen_at: datetime
    last_seen_at: datetime
    is_new: bool
    is_quiet: bool
    is_exposed: bool
    is_sensitive: bool
    is_documented: bool
    is_public: bool
    auth_expectation: Literal["UNKNOWN", "REQUIRED", "OPEN"]
    unauth_success_seen: bool
    last_unauth_success_at: datetime | None
    requests_24h: int
    error_ratio_24h: float | None
    p95_ms_24h: float | None


class EndpointUpdate(PartialInput):
    is_sensitive: bool | None = None
    is_documented: bool | None = None
    is_public: bool | None = None
