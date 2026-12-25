"""The host application behind a real server, with the platform down, slow or failing."""

from __future__ import annotations

import http.client
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
import uvicorn
from collector import Collector, eventually, free_port
from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse

from apiguardian import GuardianMiddleware, stats


def build(**options: Any) -> FastAPI:
    app = FastAPI()

    @app.get("/invoices/{invoice_id}")
    async def read(invoice_id: str) -> JSONResponse:
        return JSONResponse({"id": invoice_id}, status_code=201, headers={"X-Custom": "kept"})

    @app.get("/chunks")
    async def chunks() -> StreamingResponse:
        return StreamingResponse(iter([b"one,", b"two,", b"three"]), media_type="text/plain")

    @app.get("/error")
    async def error() -> None:
        raise RuntimeError("application error")

    if options:
        app.add_middleware(GuardianMiddleware, key="agk_test", **options)
    return app


@contextmanager
def serve(app: FastAPI) -> Iterator[int]:
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical", lifespan="off"))
    listener = socket.create_server(("127.0.0.1", 0))
    thread = threading.Thread(target=server.run, args=([listener],), daemon=True)
    thread.start()
    eventually(lambda: server.started)
    try:
        yield listener.getsockname()[1]
    finally:
        server.should_exit = True
        thread.join(10)


Answer = tuple[int, dict[str, str], bytes]


def fetch(port: int, path: str) -> tuple[Answer, float]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    started = time.perf_counter()
    connection.request("GET", path)
    response = connection.getresponse()
    body = response.read()
    elapsed = time.perf_counter() - started
    connection.close()
    headers = {name: value for name, value in response.getheaders() if name != "date"}
    return (response.status, headers, body), elapsed


PATHS = ["/invoices/42?q=1", "/chunks", "/error", "/missing"]


@pytest.mark.parametrize("mode", ["healthy", "down", "slow", "failing", "rejecting"])
def test_responses_are_unchanged_and_not_delayed(collector: Collector, mode: str) -> None:
    collector.delay = 30 if mode == "slow" else 0
    status = {"failing": 500, "rejecting": 401}.get(mode, 202)
    collector.answer = lambda _: (status, {})
    url = f"http://127.0.0.1:{free_port()}" if mode == "down" else collector.url

    with serve(build()) as port:
        expected = {path: fetch(port, path)[0] for path in PATHS}
    # Every event is a batch of its own, so the sender is busy during all requests.
    with serve(build(url=url, batch_size=1, flush_interval=0.05)) as port:
        for _ in range(15):
            for path in PATHS:
                answer, elapsed = fetch(port, path)
                assert answer == expected[path]
                assert elapsed < 1, "far below the 3 s timeout and the 30 s delay"
        # A request is counted just after its last byte was sent.
        eventually(lambda: stats()["captured"] == 60)
