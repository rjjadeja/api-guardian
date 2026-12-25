"""Redis client, counters and names of keys."""

from __future__ import annotations

import time
from dataclasses import dataclass

from redis.asyncio import BlockingConnectionPool, Redis
from redis.exceptions import RedisError

QUEUE_KEY = "ingest"
STORAGE_FULL_KEY = "ag:storage_full"
WORKER_TICK_KEY = "ag:worker_tick"
DEMO_ACTIVE_KEY = "ag:demo:active"

REDIS_ERRORS = (RedisError, OSError, TimeoutError)


def create_redis(url: str, socket_timeout: float = 2.0) -> Redis:
    # A burst waits for a free connection. An error would send part of it to the fallback of the counter.
    pool = BlockingConnectionPool.from_url(
        url,
        decode_responses=True,
        socket_timeout=socket_timeout,
        socket_connect_timeout=2.0,
        max_connections=10,
        timeout=5,
        health_check_interval=30,
    )
    return Redis.from_pool(pool)


def stream_key(service_id: str) -> str:
    return f"ag:stream:{service_id}"


@dataclass(frozen=True)
class Allowance:
    allowed: bool
    retry_after: int


class WindowCounter:
    """Counts attempts in a window that starts with the first attempt.

    Without Redis the count is kept in the process, which is weaker but never blocks a login.
    """

    def __init__(self, redis: Redis) -> None:
        self._redis = redis
        self._local: dict[str, tuple[float, int]] = {}

    async def hit(
        self, key: str, limit: int, window_seconds: int = 60, *, fallback: bool = True
    ) -> Allowance:
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.set(f"ag:rate:{key}", 0, ex=window_seconds, nx=True)
                pipe.incr(f"ag:rate:{key}")
                pipe.ttl(f"ag:rate:{key}")
                _, count, ttl = await pipe.execute()
        except REDIS_ERRORS:
            if not fallback:
                raise
            return self._hit_local(key, limit, window_seconds)
        return Allowance(int(count) <= limit, max(1, int(ttl)))

    def _hit_local(self, key: str, limit: int, window_seconds: int) -> Allowance:
        now = time.monotonic()
        if len(self._local) > 10_000:
            self._local = {k: v for k, v in self._local.items() if v[0] > now}
        ends_at, count = self._local.get(key, (0.0, 0))
        if ends_at <= now:
            ends_at, count = now + window_seconds, 0
        self._local[key] = (ends_at, count + 1)
        return Allowance(count + 1 <= limit, max(1, round(ends_at - now)))
