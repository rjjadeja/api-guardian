"""Distribution of stream messages to the connections of this process."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from redis.asyncio import Redis

from app.core.clock import Clock
from app.core.problems import ProblemError
from app.core.redis import REDIS_ERRORS, stream_key

logger = logging.getLogger(__name__)

MAX_PER_USER = 5
MAX_PER_PROCESS = 50
QUEUE_SIZE = 100
BLOCK_MS = 1_000
RETRY_SECONDS = 1.0
PING_SECONDS = 15.0


@dataclass(frozen=True)
class Message:
    event: str
    data: str
    id: str | None = None

    def encode(self) -> str:
        head = f"id: {self.id}\n" if self.id else ""
        return f"{head}event: {self.event}\ndata: {self.data}\n\n"


def reset(reason: str) -> Message:
    return Message("reset", json.dumps({"reason": reason}))


def bye(reason: str) -> Message:
    return Message("bye", json.dumps({"reason": reason}))


def position(entry_id: str) -> tuple[int, int]:
    time, _, number = entry_id.partition("-")
    return int(time), int(number)


@dataclass(eq=False)
class Subscriber:
    service_id: UUID
    user_id: UUID
    after: str = "0-0"
    queue: asyncio.Queue[Message] = field(default_factory=lambda: asyncio.Queue(QUEUE_SIZE))

    def offer(self, message: Message) -> None:
        if message.id is not None and position(message.id) <= position(self.after):
            return
        if self.queue.full():
            while not self.queue.empty():
                self.queue.get_nowait()
            message = reset("slow_consumer")
        self.queue.put_nowait(message)


class StreamHub:
    """One reader task serves all connections, so Redis connections do not grow with viewers."""

    def __init__(self, redis: Redis, clock: Clock, ping_seconds: float = PING_SECONDS) -> None:
        self._redis: Any = redis  # the reply types of the library cover every protocol version
        self._clock = clock
        self._ping = ping_seconds
        self._subscribers: set[Subscriber] = set()
        self._cursors: dict[UUID, str] = {}
        self._reader: asyncio.Task[None] | None = None
        self._closing = False

    async def subscribe(self, service_id: UUID, user_id: UUID, last_event_id: str | None) -> Subscriber:
        """Register a connection; messages missed since `last_event_id` are already in its queue."""
        of_user = sum(s.user_id == user_id for s in self._subscribers)
        if of_user >= MAX_PER_USER or len(self._subscribers) >= MAX_PER_PROCESS:
            raise ProblemError("rate-limited", "Too many open live streams.", retry_after=30)
        subscriber = Subscriber(service_id, user_id)
        self._subscribers.add(subscriber)
        try:
            if service_id not in self._cursors:
                newest = await self._redis.xrevrange(stream_key(str(service_id)), count=1)
                self._cursors.setdefault(service_id, newest[0][0] if newest else "0-0")
            if last_event_id is not None:
                await self._replay(subscriber, last_event_id)
        except REDIS_ERRORS as error:
            self.unsubscribe(subscriber)
            raise ProblemError(
                "queue-unavailable", "Live updates are not available at the moment.", retry_after=10
            ) from error
        except BaseException:
            self.unsubscribe(subscriber)
            raise
        if self._reader is None or self._reader.done():
            self._reader = asyncio.create_task(self._read())
        if self._closing:
            subscriber.offer(bye("shutdown"))
        return subscriber

    def unsubscribe(self, subscriber: Subscriber) -> None:
        self._subscribers.discard(subscriber)
        if all(s.service_id != subscriber.service_id for s in self._subscribers):
            self._cursors.pop(subscriber.service_id, None)

    async def _replay(self, subscriber: Subscriber, last_event_id: str) -> None:
        entries = await self._redis.xrange(stream_key(str(subscriber.service_id)))
        if not entries or position(last_event_id) < position(entries[0][0]):
            subscriber.offer(reset("replay_unavailable"))
            subscriber.after = entries[-1][0] if entries else "0-0"
            return
        subscriber.after = last_event_id
        self._deliver([subscriber], entries)
        subscriber.after = max(last_event_id, entries[-1][0], key=position)

    @staticmethod
    def _deliver(subscribers: Iterable[Subscriber], entries: Iterable[tuple[str, dict[str, str]]]) -> None:
        targets = list(subscribers)
        for entry_id, fields in entries:
            message = Message(fields["event"], fields["data"], entry_id)
            for subscriber in targets:
                subscriber.offer(message)

    async def _read(self) -> None:
        while self._subscribers and not self._closing:
            cursors: dict[Any, Any] = {stream_key(str(s)): after for s, after in self._cursors.items()}
            if not cursors:
                await asyncio.sleep(0.05)
                continue
            try:
                found = await self._redis.xread(cursors, count=QUEUE_SIZE, block=BLOCK_MS)
            except REDIS_ERRORS as error:
                logger.warning("reading the live stream failed", extra={"error": type(error).__name__})
                await asyncio.sleep(RETRY_SECONDS)
                continue
            by_key = {stream_key(str(service_id)): service_id for service_id in self._cursors}
            for key, entries in found or []:
                if (service_id := by_key.get(key)) is not None and entries:
                    self._cursors[service_id] = entries[-1][0]
                    self._deliver((s for s in self._subscribers if s.service_id == service_id), entries)

    async def messages(self, subscriber: Subscriber, expires_at: datetime) -> AsyncIterator[str]:
        """Text of the event stream until the token expires, the process stops or the client leaves."""
        try:
            yield "retry: 3000\n\n"
            while True:
                remaining = (expires_at - self._clock.now()).total_seconds()
                if remaining <= 0:
                    yield bye("token_expired").encode()
                    return
                try:
                    message = await asyncio.wait_for(subscriber.queue.get(), min(self._ping, remaining))
                except TimeoutError:
                    if remaining > self._ping:
                        yield ": ping\n\n"
                    continue
                yield message.encode()
                if message.event == "bye":
                    return
        finally:
            self.unsubscribe(subscriber)

    def shut_down(self) -> None:
        """Say goodbye to every connection, so that the server can stop without waiting for them."""
        self._closing = True
        for subscriber in self._subscribers:
            subscriber.offer(bye("shutdown"))

    async def close(self) -> None:
        self.shut_down()
        if self._reader is not None:
            self._reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reader
