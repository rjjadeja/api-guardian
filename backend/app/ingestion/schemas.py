from __future__ import annotations

import re
from datetime import datetime
from ipaddress import IPv6Address, ip_address
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
)

from app.core.schemas import HttpMethod, SafeText

MAX_EVENTS = 500
UNMATCHED = "__unmatched__"
_ROUTE = re.compile(r"/[^?#\s\x00-\x1f\x7f]*|__unmatched__")


def _text_only(value: object) -> object:
    if not isinstance(value, str):
        raise ValueError("must be a string")
    return value


def _route(value: str) -> str:
    if _ROUTE.fullmatch(value) is None:
        raise ValueError("must be a route template")
    return value


def _address(value: str) -> str:
    if "%" in value:
        raise ValueError("must not contain a zone")
    address = ip_address(value)
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return str(address)


Timestamp = Annotated[AwareDatetime, Field(strict=False), BeforeValidator(_text_only)]
Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:@\-]{1,64}$")]


class EventIn(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore", frozen=True)

    ts: Timestamp
    method: HttpMethod
    route: Annotated[str, Field(min_length=1, max_length=200), AfterValidator(_route)]
    status: Annotated[int, Field(ge=100, le=599)]
    latency_ms: Annotated[float, Field(ge=0, le=600_000, allow_inf_nan=False)]
    response_bytes: Annotated[int, Field(ge=0, le=2**53 - 1)] | None = None
    client_id: Identifier | None = None
    ip: Annotated[str, Field(max_length=45), AfterValidator(_address)] | None = None
    credentials_present: bool
    authenticated: bool | None = None
    owner_id: Identifier | None = None
    resource_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")] | None = None
    resource_sequential: bool | None = None


class SdkIn(BaseModel):
    name: Annotated[SafeText, Field(min_length=1, max_length=32)]
    version: Annotated[SafeText, Field(min_length=1, max_length=32)]


class BatchIn(BaseModel):
    """The envelope. Events are validated one by one afterwards."""

    model_config = ConfigDict(extra="ignore")

    batch_id: UUID
    sent_at: Timestamp
    sdk: SdkIn
    service_ref: Annotated[str, StringConstraints(pattern=r"^[a-z0-9]{12}$")] | None = None
    events: Annotated[list[Any], Field(min_length=1)]


class EventError(BaseModel):
    index: int
    field: str
    code: Literal["invalid", "ts_too_old", "ts_in_future"]


class IngestResult(BaseModel):
    batch_id: UUID
    accepted: int
    rejected: int
    ignored_fields: int
    errors: list[EventError]


class StoredEvent(BaseModel):
    """An accepted event in the form in which it is queued and stored."""

    model_config = ConfigDict(frozen=True)

    ts: datetime
    method: str
    route: str
    status: int
    latency_ms: float
    response_bytes: int | None
    client_key: str | None
    ip: str | None
    owner_key: int | None
    resource_key: int | None
    resource_sequential: bool | None
    credentials_present: bool
    authenticated: bool | None


class QueuedBatch(BaseModel):
    service_id: UUID
    batch_id: UUID
    received_at: datetime
    sdk_name: str
    sdk_version: str
    events: list[StoredEvent]
