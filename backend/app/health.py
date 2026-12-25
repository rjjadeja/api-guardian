"""Health of the platform itself."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from app import __version__
from app.context import AppContext, Context
from app.core.redis import QUEUE_KEY, REDIS_ERRORS, WORKER_TICK_KEY

WORKER_LATE = timedelta(minutes=2)

router = APIRouter(tags=["system"])


class SystemHealth(BaseModel):
    status: Literal["ok", "degraded", "unavailable"]
    version: str
    database: Literal["up", "down"]
    redis: Literal["up", "down"]
    queue_length: int | None
    last_worker_tick_at: datetime | None


async def check(ctx: AppContext) -> SystemHealth:
    try:
        await ctx.db.ping()
        database = True
    except (SQLAlchemyError, OSError, TimeoutError):
        database = False
    queue_length: int | None = None
    last_tick: datetime | None = None
    try:
        async with ctx.redis.pipeline(transaction=False) as pipe:
            pipe.llen(QUEUE_KEY)
            pipe.get(WORKER_TICK_KEY)
            queue_length, raw_tick = await pipe.execute()
        redis = True
        last_tick = datetime.fromisoformat(raw_tick) if raw_tick else None
    except REDIS_ERRORS:
        redis = False
    worker_late = last_tick is None or ctx.clock.now() - last_tick > WORKER_LATE
    healthy = redis and not worker_late and (queue_length or 0) < ctx.settings.ingest_queue_max
    return SystemHealth(
        status="unavailable" if not database else "ok" if healthy else "degraded",
        version=__version__,
        database="up" if database else "down",
        redis="up" if redis else "down",
        queue_length=queue_length,
        last_worker_tick_at=last_tick,
    )


@router.get("/health", operation_id="getHealth", responses={503: {"model": SystemHealth}})
async def health(ctx: Context, response: Response) -> SystemHealth:
    result = await check(ctx)
    if result.database == "down":
        response.status_code = 503
    return result
