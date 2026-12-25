"""Queueing, retries and shutdown."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from collector import Collector, Received, eventually, free_port

from apiguardian import client as client_module
from apiguardian.client import Client, backoff
from apiguardian.config import load_config

KEY = "agk_k3v9x2m7q4ab_test"


def make(url: str, **options: Any) -> Client:
    return Client(load_config(key=KEY, url=url, env={}, **{"flush_interval": 0.05, **options}))


def fill(client: Client, count: int) -> None:
    for number in range(count):
        client.submit({"number": number})


@contextmanager
def quick_retries(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[int, float | None]]]:
    waits: list[tuple[int, float | None]] = []

    def record(attempt: int, retry_after: float | None) -> float:
        waits.append((attempt, retry_after))
        return 0.0

    monkeypatch.setattr(client_module, "backoff", record)
    yield waits


def test_a_batch_is_sent_when_it_is_full(collector: Collector) -> None:
    client = make(collector.url, batch_size=10, flush_interval=60)
    fill(client, 25)
    collector.wait(2)
    time.sleep(0.2)
    assert [len(r.batch["events"]) for r in collector.requests] == [10, 10]
    assert client.stats() == {"captured": 25, "sent": 20, "dropped": 0, "queued": 5}


def test_a_batch_is_sent_after_the_interval(collector: Collector) -> None:
    client = make(collector.url)
    fill(client, 3)
    collector.wait()
    batch = collector.requests[0].batch
    assert batch["sdk"] == {"name": "python", "version": "1.0.0"}
    assert [event["number"] for event in batch["events"]] == [0, 1, 2]


def test_small_bodies_are_not_compressed(collector: Collector) -> None:
    fill(make(collector.url), 1)
    assert "content-encoding" not in collector.wait()[0].headers


def test_the_queue_is_bounded_and_drops_the_oldest_events(collector: Collector) -> None:
    collector.delay = 30
    client = make(collector.url, queue_size=50, batch_size=10)
    fill(client, 500)
    assert client.stats() == {"captured": 500, "sent": 0, "dropped": 450, "queued": 50}
    waiting = [event["number"] for event in client._queue]
    assert waiting == list(range(500 - len(waiting), 500))


def test_the_limit_includes_the_batch_in_flight(collector: Collector) -> None:
    collector.delay = 30
    client = make(collector.url, queue_size=20, batch_size=10)
    fill(client, 10)
    collector.wait()
    for number in range(100):
        client.submit({"number": number})
        assert client.stats()["queued"] <= 20
    assert client.stats()["dropped"] == 90


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_retries_repeat_the_same_batch(
    collector: Collector, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    def answer(_: Received) -> tuple[int, dict[str, str]]:
        return (status, {"Retry-After": "7"}) if len(collector.requests) < 3 else (202, {})

    collector.answer = answer
    with quick_retries(monkeypatch) as waits:
        client = make(collector.url)
        fill(client, 2)
        eventually(lambda: client.stats()["sent"] == 2)
    assert len({r.raw for r in collector.requests}) == 1
    assert len(collector.requests) == 3
    assert waits == [(0, 7.0), (1, 7.0)]


def test_a_batch_is_dropped_after_eight_attempts(
    collector: Collector, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    collector.answer = lambda _: (503, {})
    with quick_retries(monkeypatch), caplog.at_level(logging.WARNING, logger="apiguardian"):
        client = make(collector.url)
        fill(client, 2)
        eventually(lambda: client.stats()["dropped"] == 2)
        fill(client, 2)
        eventually(lambda: client.stats()["dropped"] == 4)
    assert len(collector.requests) == 16
    assert len(caplog.records) == 1, "at most one warning per minute"


def test_backoff_grows_has_jitter_and_respects_retry_after() -> None:
    for attempt in range(12):
        limit = min(60.0, 2.0**attempt)
        waits = [backoff(attempt, None) for _ in range(200)]
        assert all(0 <= wait <= limit for wait in waits)
        assert max(waits) > limit / 2
        assert len(set(waits)) > 100
    assert all(20 <= backoff(0, 20) <= 21 for _ in range(100))
    assert backoff(0, 1e9) <= 301


@pytest.mark.parametrize("status", [401, 403])
def test_a_rejected_key_pauses_capture(
    collector: Collector, caplog: pytest.LogCaptureFixture, status: int
) -> None:
    collector.answer = lambda _: (status, {})
    client = make(collector.url)
    with caplog.at_level(logging.WARNING, logger="apiguardian"):
        fill(client, 5)
        eventually(lambda: client.stats()["dropped"] == 5)
        fill(client, 5)
        time.sleep(0.2)
        assert client.stats() == {"captured": 10, "sent": 0, "dropped": 10, "queued": 0}
        assert len(collector.requests) == 1

        client._paused_until = 0
        collector.answer = lambda _: (202, {})
        fill(client, 1)
        eventually(lambda: client.stats()["sent"] == 1)
    assert len(caplog.records) == 1


def test_a_batch_that_is_too_large_is_split(collector: Collector) -> None:
    collector.answer = lambda r: (413 if len(r.batch["events"]) > 2 else 202, {})
    client = make(collector.url, batch_size=8)
    fill(client, 8)
    eventually(lambda: client.stats()["sent"] == 8)
    accepted = [r.batch for r in collector.requests if len(r.batch["events"]) <= 2]
    numbers = [event["number"] for batch in accepted for event in batch["events"]]
    assert numbers == list(range(8))
    assert len({r.batch["batch_id"] for r in collector.requests}) == len(collector.requests)


def test_a_single_event_that_is_too_large_is_dropped(collector: Collector) -> None:
    collector.answer = lambda _: (413, {})
    client = make(collector.url)
    fill(client, 2)
    eventually(lambda: client.stats()["dropped"] == 2)
    assert len(collector.requests) == 3


def test_other_client_errors_are_not_retried(collector: Collector) -> None:
    collector.answer = lambda _: (422, {})
    client = make(collector.url)
    fill(client, 1)
    eventually(lambda: client.stats()["dropped"] == 1)
    assert len(collector.requests) == 1


def test_redirects_are_not_followed(collector: Collector) -> None:
    collector.answer = lambda _: (302, {"Location": f"{collector.url}/elsewhere"})
    client = make(collector.url)
    fill(client, 1)
    eventually(lambda: client.stats()["dropped"] == 1)
    assert [r.path for r in collector.requests] == ["/api/v1/ingest"]


def test_the_timeout_covers_the_whole_request() -> None:
    """A server that sends one byte at a time would keep a plain socket timeout alive."""
    import socket
    import threading

    from apiguardian.transport import post

    server = socket.create_server(("127.0.0.1", 0))

    def drip() -> None:
        connection, _ = server.accept()
        with connection:
            try:
                for byte in b"HTTP/1.1 202 Accepted\r\nX-Slow: " + b"a" * 200:
                    connection.sendall(bytes([byte]))
                    time.sleep(0.05)
            except OSError:
                pass

    threading.Thread(target=drip, daemon=True).start()
    started = time.monotonic()
    with pytest.raises(OSError):
        post(f"http://127.0.0.1:{server.getsockname()[1]}/", b"{}", {}, 0.5)
    assert time.monotonic() - started < 1.5
    server.close()


def test_shutdown_sends_what_is_waiting(collector: Collector) -> None:
    client = make(collector.url, flush_interval=60, batch_size=10)
    fill(client, 25)
    client.shutdown()
    assert client.stats() == {"captured": 25, "sent": 25, "dropped": 0, "queued": 0}


@pytest.mark.parametrize("mode", ["down", "slow", "retrying"])
def test_shutdown_is_limited_to_two_seconds(collector: Collector, mode: str) -> None:
    collector.delay = 30 if mode == "slow" else 0
    collector.answer = lambda _: (503, {"Retry-After": "60"})
    url = f"http://127.0.0.1:{free_port()}" if mode == "down" else collector.url
    client = make(url)
    fill(client, 5)
    time.sleep(0.2)
    started = time.monotonic()
    client.shutdown()
    assert time.monotonic() - started < 2.5


def test_a_forked_child_starts_with_an_empty_queue(
    collector: Collector, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make(collector.url, flush_interval=60)
    with monkeypatch.context() as parent:
        # Threads of the parent do not exist in the child.
        parent.setattr(threading.Thread, "start", lambda _: None)
        fill(client, 5)
    client_module._after_fork()
    assert client.stats() == {"captured": 0, "sent": 0, "dropped": 0, "queued": 0}
    fill(client, 1)
    client.shutdown()
    assert client.stats()["sent"] == 1


def test_the_interpreter_exits_and_flushes(collector: Collector) -> None:
    script = """
        from apiguardian.client import Client
        from apiguardian.config import load_config
        client = Client(load_config(key="agk_test", url=%s))
        client.submit({"number": 1})
    """
    started = time.monotonic()
    code = textwrap.dedent(script) % json.dumps(collector.url)
    subprocess.run([sys.executable, "-c", code], check=True, timeout=20)
    assert time.monotonic() - started < 15
    assert collector.events == [{"number": 1}]
