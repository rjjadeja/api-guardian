from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from starlette.requests import Request

from app.context import AppContext
from app.core.problems import ProblemError
from app.core.redis import QUEUE_KEY, REDIS_ERRORS, STORAGE_FULL_KEY
from app.core.security import sha256
from app.ingestion import repository
from app.ingestion.body import parse_json, read_body
from app.ingestion.queue import Publisher
from app.ingestion.schemas import MAX_EVENTS, BatchIn, IngestResult, QueuedBatch
from app.ingestion.validation import validate_events

logger = logging.getLogger(__name__)

RETRY_SECONDS = 10
MAX_KEY_LENGTH = 200


@dataclass(frozen=True)
class KeyInfo:
    key_id: UUID
    service_id: UUID
    public_ref: str


async def ingest(ctx: AppContext, publisher: Publisher, request: Request, key: str | None) -> IngestResult:
    body = await read_body(request)
    info = await _authenticate(ctx, key)
    batch = _parse_envelope(parse_json(body))
    if batch.service_ref is not None and batch.service_ref != info.public_ref:
        raise ProblemError("key-service-mismatch", "The key belongs to another service.")
    redis_works = await _limit_rate(ctx, info)
    result = validate_events(batch.events, ctx.clock.now())
    if not result.accepted:
        raise ProblemError(
            "no-valid-events",
            "None of the events is valid.",
            errors=[{"field": f"events.{e.index}.{e.field}", "message": e.code} for e in result.errors],
        )
    if not redis_works:
        raise _queue_unavailable()
    await _check_capacity(ctx)
    queued = QueuedBatch(
        service_id=info.service_id,
        batch_id=batch.batch_id,
        received_at=ctx.clock.now(),
        sdk_name=batch.sdk.name,
        sdk_version=batch.sdk.version,
        events=result.accepted,
    )
    try:
        await publisher.publish(queued)
    except Exception as error:
        # The broker library wraps connection errors in several unrelated types.
        logger.warning("publishing failed", extra={"error": type(error).__name__})
        raise _queue_unavailable() from error
    return IngestResult(
        batch_id=batch.batch_id,
        accepted=len(result.accepted),
        rejected=result.rejected,
        ignored_fields=result.ignored_fields,
        errors=result.errors,
    )


def _queue_unavailable() -> ProblemError:
    return ProblemError(
        "queue-unavailable", "The batch was not accepted. Please send it again.", retry_after=RETRY_SECONDS
    )


async def _authenticate(ctx: AppContext, key: str | None) -> KeyInfo:
    if key and len(key) <= MAX_KEY_LENGTH:
        key_hash = sha256(key)
        cached: KeyInfo | None = ctx.ingest_keys.get(key_hash)
        if cached is not None:
            return cached
        async with ctx.db.begin() as conn:
            row = await repository.key_by_hash(conn, key_hash)
            if row is not None:
                await repository.touch_key(conn, row["id"], ctx.clock.now())
        if row is not None:
            info = KeyInfo(row["id"], row["service_id"], row["public_ref"])
            ctx.ingest_keys.put(key_hash, info)
            return info
    raise ProblemError("invalid-ingest-key", "The ingestion key is missing, unknown or revoked.")


def _parse_envelope(raw: Any) -> BatchIn:
    if isinstance(raw, dict) and isinstance(raw.get("events"), list) and len(raw["events"]) > MAX_EVENTS:
        raise ProblemError("too-many-events", f"A batch holds at most {MAX_EVENTS} events.")
    try:
        return BatchIn.model_validate(raw)
    except ValidationError as error:
        items = error.errors(include_url=False, include_input=False)
        raise ProblemError(
            "validation-error",
            "The batch does not match the schema.",
            errors=[{"field": ".".join(map(str, e["loc"])) or "body", "message": e["msg"]} for e in items],
        ) from None


async def _limit_rate(ctx: AppContext, info: KeyInfo) -> bool:
    """Apply the limit per key. False means that Redis does not answer."""
    limit = ctx.settings.ingest_batches_per_minute
    try:
        allowance = await ctx.counter.hit(f"ingest:{info.key_id}", limit, fallback=False)
    except REDIS_ERRORS:
        return False
    if not allowance.allowed:
        raise ProblemError(
            "rate-limited", f"At most {limit} batches per minute.", retry_after=allowance.retry_after
        )
    return True


async def _check_capacity(ctx: AppContext) -> None:
    try:
        async with ctx.redis.pipeline(transaction=False) as pipe:
            pipe.llen(QUEUE_KEY)
            pipe.exists(STORAGE_FULL_KEY)
            length, storage_full = await pipe.execute()
    except REDIS_ERRORS as error:
        raise _queue_unavailable() from error
    if storage_full:
        raise ProblemError("storage-limit", "The storage of the platform is almost full.", retry_after=3600)
    if length >= ctx.settings.ingest_queue_max:
        raise _queue_unavailable()
