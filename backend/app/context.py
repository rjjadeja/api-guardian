"""Shared resources of a process."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis

from app.core.cache import TtlCache
from app.core.clock import Clock, SystemClock
from app.core.db import Database
from app.core.redis import WindowCounter, create_redis
from app.core.security import Passwords
from app.core.settings import Settings


@dataclass
class AppContext:
    settings: Settings
    clock: Clock
    db: Database
    redis: Redis
    counter: WindowCounter
    passwords: Passwords = field(default_factory=Passwords)
    users: TtlCache = field(default_factory=lambda: TtlCache(ttl_seconds=30))
    ingest_keys: TtlCache = field(default_factory=lambda: TtlCache(ttl_seconds=30))
    demo_noted: TtlCache = field(default_factory=lambda: TtlCache(ttl_seconds=60))

    @classmethod
    def create(
        cls,
        settings: Settings,
        clock: Clock | None = None,
        *,
        pool_size: int | None = None,
        max_overflow: int | None = None,
    ) -> AppContext:
        redis = create_redis(settings.redis_url.get_secret_value())
        return cls(
            settings=settings,
            clock=clock or SystemClock(),
            db=Database(
                settings.database_url.get_secret_value(),
                settings.db_pool_size if pool_size is None else pool_size,
                settings.db_max_overflow if max_overflow is None else max_overflow,
            ),
            redis=redis,
            counter=WindowCounter(redis),
        )

    async def close(self) -> None:
        await self.redis.aclose()
        await self.db.close()


def get_context(request: Request) -> AppContext:
    context: AppContext = request.app.state.context
    return context


Context = Annotated[AppContext, Depends(get_context)]
