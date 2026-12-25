"""Send simulated traffic to the ingestion endpoint in real time."""

from __future__ import annotations

import gzip
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from . import __version__
from .events import iter_events
from .scenarios import Simulation

MAX_BATCH = 500
MAX_ATTEMPTS = 8
TICK = timedelta(seconds=5)
RETRYABLE = frozenset({429, 500, 502, 503, 504})

type Post = Callable[[bytes], tuple[int, float]]


class RejectedError(Exception):
    """The platform refused a batch for a reason that a retry cannot fix."""


def encode_batch(events: list[dict[str, Any]], sent_at: datetime) -> bytes:
    body = {
        "batch_id": str(uuid4()),
        "sent_at": sent_at.isoformat(),
        "sdk": {"name": "simulator", "version": __version__},
        "events": [{**event, "ts": event["ts"].isoformat()} for event in events],
    }
    return gzip.compress(json.dumps(body, separators=(",", ":")).encode())


def http_post(url: str, key: str, timeout: float = 5.0) -> Post:
    address = url.rstrip("/") + "/api/v1/ingest"
    if not address.startswith(("http://", "https://")):
        raise ValueError("the address must start with http:// or https://")

    def post(body: bytes) -> tuple[int, float]:
        """Return the status and the seconds to wait before a retry; status 0 is a network error."""
        headers = {"X-Ingest-Key": key, "Content-Type": "application/json", "Content-Encoding": "gzip"}
        request = urllib.request.Request(address, body, headers, method="POST")  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
                return response.status, 0.0
        except urllib.error.HTTPError as error:
            wait = error.headers.get("Retry-After", "")
            return error.code, float(wait) if wait.isdigit() else 0.0
        except OSError:
            return 0, 0.0

    return post


@dataclass
class LiveStats:
    sent: int = 0
    dropped: int = 0


class LiveSender:
    def __init__(
        self,
        simulation: Simulation,
        post: Post,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.simulation = simulation
        self.stats = LiveStats()
        self._post = post
        self._now = now
        self._sleep = sleep

    def run(self, until: datetime | None = None) -> LiveStats:
        """Send each slice of time once it has passed, until the given moment or forever."""
        position = self._now()
        while until is None or position < until:
            stop = position + TICK if until is None else min(until, position + TICK)
            self._sleep(max(0.0, (stop - self._now()).total_seconds()))
            for columns in self.simulation.slices(position, stop):
                self._send(iter_events(columns))
            position = stop
        return self.stats

    def _send(self, events: Iterable[dict[str, Any]]) -> None:
        pending = list(events)
        for start in range(0, len(pending), MAX_BATCH):
            batch = pending[start : start + MAX_BATCH]
            if self._deliver(encode_batch(batch, self._now())):
                self.stats.sent += len(batch)
            else:
                self.stats.dropped += len(batch)

    def _deliver(self, body: bytes) -> bool:
        for attempt in range(MAX_ATTEMPTS):
            status, wait = self._post(body)
            if status == 202:
                return True
            if status != 0 and status not in RETRYABLE:
                raise RejectedError(f"the platform answered {status}")
            self._sleep(max(wait, min(30.0, 2.0**attempt)))
        return False
