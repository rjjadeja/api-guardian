"""Bounded queue and background sender."""

from __future__ import annotations

import atexit
import gzip
import json
import logging
import os
import random
import threading
import time
import uuid
import weakref
from collections import deque
from datetime import datetime, timezone
from typing import Any

from . import transport
from ._version import __version__
from .config import Config

Event = dict[str, Any]

logger = logging.getLogger("apiguardian")

MAX_ATTEMPTS = 8
MAX_BACKOFF = 60.0
MAX_RETRY_AFTER = 300.0
REJECTED_PAUSE = 300.0
SHUTDOWN_LIMIT = 2.0
GZIP_ABOVE = 1024
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})

_clients: weakref.WeakSet[Client] = weakref.WeakSet()


def backoff(attempt: int, retry_after: float | None) -> float:
    """Seconds to wait after failed attempt number `attempt`, counted from zero."""
    wait = random.uniform(0, min(MAX_BACKOFF, 2.0**attempt))
    if retry_after is not None:
        minimum = min(retry_after, MAX_RETRY_AFTER)
        if minimum > wait:
            return minimum + random.uniform(0, 1)
    return wait


class Client:
    def __init__(self, config: Config) -> None:
        self._config = config
        self._last_warning = float("-inf")
        self._key_warning_sent = False
        self._reset()
        _clients.add(self)

    def _reset(self) -> None:
        self._wake = threading.Condition()
        self._queue: deque[Event] = deque()
        self._thread: threading.Thread | None = None
        self._captured = self._sent = self._dropped = self._in_flight = 0
        self._paused_until = float("-inf")
        self._closing = False
        self._deadline = float("inf")

    def submit(self, event: Event) -> None:
        with self._wake:
            if self._closing:
                return
            self._captured += 1
            if time.monotonic() < self._paused_until:
                self._dropped += 1
                return
            # The batch in flight counts as well, so memory use has one fixed limit.
            if len(self._queue) + self._in_flight >= self._config.queue_size:
                self._dropped += 1
                if not self._queue:
                    return
                self._queue.popleft()
            self._queue.append(event)
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run, name="apiguardian-sender", daemon=True
                )
                self._thread.start()
            if len(self._queue) >= self._config.batch_size:
                self._wake.notify()

    def stats(self) -> dict[str, int]:
        with self._wake:
            return {
                "captured": self._captured,
                "sent": self._sent,
                "dropped": self._dropped,
                "queued": len(self._queue) + self._in_flight,
            }

    def shutdown(self, limit: float = SHUTDOWN_LIMIT) -> None:
        """Send what is waiting, for at most `limit` seconds, and stop."""
        with self._wake:
            self._closing = True
            self._deadline = time.monotonic() + limit
            thread = self._thread
            self._wake.notify_all()
        if thread is not None and thread is not threading.current_thread():
            thread.join(limit)

    def _run(self) -> None:
        while True:
            try:
                batch = self._next_batch()
                if batch is None:
                    return
                self._deliver(batch)
            except Exception as error:
                self._settle(self._in_flight, sent=False)
                self._warn("sending failed: %s", type(error).__name__)

    def _next_batch(self) -> list[Event] | None:
        size = self._config.batch_size
        with self._wake:
            self._wake.wait_for(
                lambda: self._closing or len(self._queue) >= size, self._config.flush_interval
            )
            while not self._queue:
                if self._closing:
                    return None
                self._wake.wait_for(
                    lambda: self._closing or len(self._queue) >= size, self._config.flush_interval
                )
            if time.monotonic() >= self._deadline:
                return None
            batch = [self._queue.popleft() for _ in range(min(size, len(self._queue)))]
            self._in_flight = len(batch)
            return batch

    def _deliver(self, events: list[Event]) -> None:
        parts = [events]
        while parts:
            part = parts.pop(0)
            status = self._send(part)
            if status == 413 and len(part) > 1:
                middle = len(part) // 2
                parts[:0] = [part[:middle], part[middle:]]
                continue
            self._settle(len(part), sent=status == 202)
            if status in (401, 403):
                self._pause(sum(map(len, parts)))
                return

    def _send(self, events: list[Event]) -> int | None:
        """Send one batch with retries. Returns the final status, or None without an answer."""
        body, headers = self._encode(events)
        url = f"{self._config.url}/api/v1/ingest"
        reply: transport.Reply | None = None
        for attempt in range(MAX_ATTEMPTS):
            timeout = min(self._config.timeout, self._deadline - time.monotonic())
            if timeout <= 0:
                break
            try:
                reply = transport.post(url, body, headers, timeout)
            except OSError:
                reply = None
            if reply is not None and reply.status not in RETRY_STATUS:
                if reply.status not in (202, 401, 403, 413):
                    self._warn("the platform rejected a batch with status %s", reply.status)
                return reply.status
            if attempt + 1 < MAX_ATTEMPTS and not self._sleep(
                backoff(attempt, reply.retry_after if reply else None)
            ):
                break
        self._warn("the platform cannot be reached, %s events were dropped", len(events))
        return reply.status if reply else None

    def _encode(self, events: list[Event]) -> tuple[bytes, dict[str, str]]:
        sent_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        document = {
            "batch_id": str(uuid.uuid4()),
            "sent_at": sent_at.replace("+00:00", "Z"),
            "sdk": {"name": "python", "version": __version__},
            "events": events,
        }
        body = json.dumps(document, separators=(",", ":"), allow_nan=False).encode()
        headers = {
            "Content-Type": "application/json",
            "User-Agent": f"api-guardian-python/{__version__}",
            "X-Ingest-Key": self._config.key,
        }
        if len(body) > GZIP_ABOVE:
            body = gzip.compress(body, compresslevel=6)
            headers["Content-Encoding"] = "gzip"
        return body, headers

    def _sleep(self, seconds: float) -> bool:
        """Wait before a retry. Returns False when the process is shutting down."""
        with self._wake:
            return not self._wake.wait_for(lambda: self._closing, seconds)

    def _settle(self, count: int, *, sent: bool) -> None:
        with self._wake:
            self._in_flight -= count
            if sent:
                self._sent += count
            else:
                self._dropped += count

    def _pause(self, undelivered: int) -> None:
        with self._wake:
            self._in_flight -= undelivered
            self._dropped += undelivered + len(self._queue)
            self._queue.clear()
            self._paused_until = time.monotonic() + REJECTED_PAUSE
        if not self._key_warning_sent:
            self._key_warning_sent = True
            logger.warning(
                "API Guardian: the ingestion key was rejected, events are discarded for 5 minutes"
            )

    def _warn(self, message: str, *args: object) -> None:
        now = time.monotonic()
        if now - self._last_warning >= 60:
            self._last_warning = now
            logger.warning("API Guardian: " + message, *args)


def stats() -> dict[str, int]:
    """Counters of this process, summed over all middleware instances."""
    total = {"captured": 0, "sent": 0, "dropped": 0, "queued": 0}
    for client in list(_clients):
        for name, value in client.stats().items():
            total[name] += value
    return total


def shutdown(limit: float = SHUTDOWN_LIMIT) -> None:
    """Send waiting events now. Runs on its own when the interpreter exits."""
    deadline = time.monotonic() + limit
    for client in list(_clients):
        client.shutdown(max(0.0, deadline - time.monotonic()))


def _after_fork() -> None:
    # The parent sends what it had queued. The child starts empty, with its own thread and lock.
    for client in list(_clients):
        client._reset()


atexit.register(shutdown)
if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)
