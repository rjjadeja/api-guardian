"""Validation and normalisation of single events; pure functions."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from pydantic import ValidationError

from app.ingestion.schemas import EventError, EventIn, StoredEvent

MAX_AGE = timedelta(hours=24)
MAX_AHEAD = timedelta(minutes=5)
MAX_ERRORS = 20
_KNOWN_FIELDS = frozenset(EventIn.model_fields)
_IDENTIFIER_SEGMENT = re.compile(
    r"\d+|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[0-9a-fA-F]{16,}"
)


@dataclass(frozen=True)
class ValidatedEvents:
    accepted: list[StoredEvent]
    rejected: int
    ignored_fields: int
    errors: list[EventError]


def normalise_route(route: str) -> str:
    """Replace segments that look like identifiers, in case an SDK sends a raw path."""
    return "/".join("{id}" if _IDENTIFIER_SEGMENT.fullmatch(part) else part for part in route.split("/"))


def signed64(raw: bytes) -> int:
    return int.from_bytes(raw[:8], "big", signed=True)


def validate_events(raw_events: Sequence[Any], now: datetime) -> ValidatedEvents:
    accepted: list[StoredEvent] = []
    errors: list[EventError] = []
    rejected = ignored = 0
    for index, raw in enumerate(raw_events):
        if isinstance(raw, dict):
            ignored += len(raw.keys() - _KNOWN_FIELDS)
        result = _validate(index, raw, now)
        if isinstance(result, StoredEvent):
            accepted.append(result)
            continue
        rejected += 1
        if len(errors) < MAX_ERRORS:
            errors.append(result)
    return ValidatedEvents(accepted, rejected, ignored, errors)


def _validate(index: int, raw: Any, now: datetime) -> StoredEvent | EventError:
    try:
        event = EventIn.model_validate(raw)
    except ValidationError as error:
        location = error.errors(include_url=False, include_input=False)[0]["loc"]
        return EventError(index=index, field=str(location[0]) if location else "", code="invalid")
    if event.ts < now - MAX_AGE:
        return EventError(index=index, field="ts", code="ts_too_old")
    if event.ts > now + MAX_AHEAD:
        return EventError(index=index, field="ts", code="ts_in_future")
    return StoredEvent(
        ts=event.ts,
        method=event.method,
        route=normalise_route(event.route),
        status=event.status,
        latency_ms=event.latency_ms,
        response_bytes=event.response_bytes,
        client_key=event.client_id,
        ip=event.ip,
        owner_key=signed64(hashlib.sha256(event.owner_id.encode()).digest()) if event.owner_id else None,
        resource_key=signed64(bytes.fromhex(event.resource_hash)) if event.resource_hash else None,
        resource_sequential=event.resource_sequential,
        credentials_present=event.credentials_present,
        authenticated=event.authenticated,
    )
