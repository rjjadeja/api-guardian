"""What is captured, checked on the bytes that arrive at a real collector."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import pytest
from collector import Collector, eventually
from fastapi import APIRouter, BackgroundTasks, FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import Mount, Route

from apiguardian import GuardianMiddleware, shutdown, stats

KEY = "agk_k3v9x2m7q4ab_SECRETKEYSECRETKEYSECRETKEYSECRETKEYSECRETKEY"
ALLOWED_FIELDS = {
    "ts",
    "method",
    "route",
    "status",
    "latency_ms",
    "response_bytes",
    "client_id",
    "ip",
    "credentials_present",
    "authenticated",
    "owner_id",
    "resource_hash",
    "resource_sequential",
}


def guard(app: Any, collector: Collector, **options: Any) -> TestClient:
    settings = {"key": KEY, "url": collector.url, "flush_interval": 0.05, **options}
    app.add_middleware(GuardianMiddleware, **settings)
    return TestClient(app, raise_server_exceptions=False, client=("203.0.113.77", 50000))


def events(collector: Collector, count: int) -> list[dict[str, Any]]:
    eventually(lambda: len(collector.events) >= count)
    assert len(collector.events) == count
    return collector.events


def invoices() -> FastAPI:
    app = FastAPI()

    @app.get("/invoices/{invoice_id}")
    def read(invoice_id: str) -> dict[str, str]:
        return {"id": invoice_id}

    return app


def test_nothing_private_leaves_the_process(collector: Collector) -> None:
    app = FastAPI()

    @app.post("/tenants/{tenant}/invoices/{invoice_id}")
    async def create(request: Request, tenant: str, invoice_id: str) -> JSONResponse:
        await request.body()
        request.state.user_id = "planted-user-raw"
        return JSONResponse(
            {"secret": "planted-response-body"}, headers={"X-Out": "planted-response-header"}
        )

    @app.get("/fail/{name}")
    def fail(name: str) -> None:
        raise RuntimeError(f"planted-exception {name}")

    client = guard(
        app,
        collector,
        client_id=lambda request: request.state.user_id,
        owner_id=lambda request: "planted-owner-raw",
        credential_cookies=["session"],
    )
    # Many requests, so that the body is compressed and the search covers the real format.
    for number in range(20):
        client.post(
            f"/tenants/planted-tenant/invoices/planted-path-{number}?q=planted-query",
            content=b'{"card": "planted-request-body"}',
            headers={
                "Authorization": "Bearer planted-token",
                "X-API-Key": "planted-api-key",
                "Cookie": "session=planted-cookie; other=planted-other",
                "User-Agent": "planted-agent",
                "Referer": "https://planted-referer.example",
                "X-Forwarded-For": "198.51.100.1",
            },
        )
    client.get("/fail/planted-path?token=planted-query")
    client.get("/planted-unknown-path/123456789")

    captured = events(collector, 22)
    assert any(r.headers.get("content-encoding") == "gzip" for r in collector.requests)
    for request in collector.requests:
        assert request.path == "/api/v1/ingest"
        visible = request.text + repr(
            {name: value for name, value in request.headers.items() if name != "x-ingest-key"}
        )
        for forbidden in ("planted", "123456789", "198.51.100.1", "SECRETKEY"):
            assert forbidden not in visible
        assert set(request.batch) == {"batch_id", "sent_at", "sdk", "events"}
    for event in captured:
        assert set(event) == ALLOWED_FIELDS

    first = captured[0]
    assert first["route"] == "/tenants/{tenant}/invoices/{invoice_id}"
    assert first["credentials_present"] is True
    assert first["authenticated"] is True
    for name in ("client_id", "owner_id", "resource_hash"):
        assert re.fullmatch(r"[0-9a-f]{16}", first[name])
    assert [event["status"] for event in captured[-2:]] == [500, 404]
    assert captured[-1]["route"] == "__unmatched__"
    assert captured[-1]["resource_hash"] is None


def test_event_fields(collector: Collector) -> None:
    client = guard(invoices(), collector)
    response = client.get("/invoices/41")
    client.get("/invoices/42")
    client.head("/invoices/42")
    first, second, third = events(collector, 3)

    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", first["ts"])
    assert first["method"] == "GET"
    assert first["status"] == 200
    assert first["latency_ms"] >= 0
    assert first["response_bytes"] == len(response.content)
    assert first["ip"] == "203.0.113.77"
    assert first["client_id"] is None
    assert first["credentials_present"] is False
    assert first["authenticated"] is None
    assert first["resource_sequential"] is None
    assert second["resource_sequential"] is True
    assert third["status"] == 405
    assert third["route"] == "/invoices/{invoice_id}"
    assert third["response_bytes"] == 0


def test_authenticated_follows_the_status_unless_a_hook_decides(collector: Collector) -> None:
    app = FastAPI()

    @app.get("/private")
    def private(request: Request) -> None:
        if request.headers["authorization"] != "good":
            raise HTTPException(401)

    client = guard(app, collector)
    client.get("/private", headers={"Authorization": "good"})
    client.get("/private", headers={"Authorization": "bad"})
    assert [event["authenticated"] for event in events(collector, 2)] == [True, False]


def test_authenticated_hook(collector: Collector) -> None:
    client = guard(invoices(), collector, authenticated=lambda request: False)
    client.get("/invoices/1")
    assert events(collector, 1)[0]["authenticated"] is False


def test_routes_of_nested_applications_are_templates(collector: Collector) -> None:
    async def leaf(request: Any) -> PlainTextResponse:
        return PlainTextResponse("ok")

    inner = Starlette(routes=[Route("/items/{item:int}", leaf)])
    app = Starlette(
        routes=[
            Route("/plain/{name}", leaf),
            Mount("/tenants/{tenant}", app=inner),
            Mount("/group", routes=[Mount("/deep", routes=[Route("/{leaf_id}", leaf)])]),
            Mount("/opaque", app=PlainTextResponse("raw")),
        ]
    )
    client = guard(app, collector)
    for path in ("/plain/x1", "/tenants/acme77/items/5", "/tenants/acme77/none", "/group/deep/z9"):
        client.get(path)
    client.get("/opaque/secret-file")
    client.post("/plain/x1")
    captured = events(collector, 6)
    assert [event["route"] for event in captured] == [
        "/plain/{name}",
        "/tenants/{tenant}/items/{item}",
        "__unmatched__",
        "/group/deep/{leaf_id}",
        "/opaque/{path}",
        "/plain/{name}",
    ]
    assert "acme77" not in collector.requests[0].text


def test_fastapi_routers_and_mounted_applications(collector: Collector) -> None:
    app, mounted, router = FastAPI(), invoices(), APIRouter(prefix="/v1")

    @router.get("/orders/{order_id}")
    def order(order_id: int) -> int:
        return order_id

    app.include_router(router, prefix="/api")
    mounted.include_router(router, prefix="/nested")
    app.mount("/shops/{shop}", mounted)
    client = guard(app, collector)
    client.get("/api/v1/orders/7")
    client.get("/api/v1/orders/not-a-number")
    client.get("/shops/shop99/invoices/8")
    client.get("/shops/shop99/nested/v1/orders/9")
    captured = events(collector, 4)
    assert [(event["route"], event["status"]) for event in captured] == [
        ("/api/v1/orders/{order_id}", 200),
        ("/api/v1/orders/{order_id}", 422),
        ("/shops/{shop}/invoices/{invoice_id}", 200),
        ("/shops/{shop}/nested/v1/orders/{order_id}", 200),
    ]


def test_options_event_streams_and_excluded_routes_are_skipped(collector: Collector) -> None:
    app = invoices()

    @app.get("/live")
    def live() -> StreamingResponse:
        return StreamingResponse(iter(["data: 1\n\n"]), media_type="text/event-stream")

    @app.get("/health")
    def health() -> str:
        return "ok"

    client = guard(app, collector, exclude_routes=["/health"])
    client.options("/invoices/1")
    assert client.get("/live").text == "data: 1\n\n"
    client.get("/health")
    client.get("/invoices/1")
    assert [event["route"] for event in events(collector, 1)] == ["/invoices/{invoice_id}"]


def test_websockets_pass_through(collector: Collector) -> None:
    app = invoices()

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.send_text("hello")
        await websocket.close()

    client = guard(app, collector)
    with client.websocket_connect("/ws") as session:
        assert session.receive_text() == "hello"
    client.get("/invoices/1")
    assert len(events(collector, 1)) == 1


def test_proxy_and_truncation_options(collector: Collector) -> None:
    client = guard(invoices(), collector, trust_proxy=True, truncate_ip=True)
    client.get("/invoices/1", headers={"X-Forwarded-For": "10.0.0.1, 198.51.100.44"})
    client.get("/invoices/1")
    assert [event["ip"] for event in events(collector, 2)] == ["198.51.100.0", "203.0.113.0"]


def test_client_id_without_hashing(collector: Collector) -> None:
    client = guard(
        invoices(), collector, client_id=lambda request: "service-a", hash_client_id=False
    )
    client.get("/invoices/1")
    assert events(collector, 1)[0]["client_id"] == "service-a"


@pytest.mark.parametrize("failing", ["client_id", "owner_id", "authenticated"])
def test_a_failing_hook_never_reaches_the_application(collector: Collector, failing: str) -> None:
    def broken(request: Any) -> Any:
        raise RuntimeError("hook")

    client = guard(invoices(), collector, **{failing: broken})
    assert client.get("/invoices/1").json() == {"id": "1"}
    assert events(collector, 1)[0][failing] is None


def test_an_asynchronous_hook_gives_null(collector: Collector) -> None:
    async def hook(request: Any) -> str:
        return "x"

    client = guard(invoices(), collector, client_id=hook)
    assert client.get("/invoices/1").status_code == 200
    assert events(collector, 1)[0]["client_id"] is None


def test_an_application_error_passes_through_unchanged(collector: Collector) -> None:
    error = RuntimeError("from the application")

    async def failing(scope: Any, receive: Any, send: Any) -> None:
        raise error

    async def ignore(*_: Any) -> Any:
        return None

    middleware = GuardianMiddleware(failing, key=KEY, url=collector.url, flush_interval=0.05)
    scope = {"type": "http", "method": "GET", "path": "/", "headers": []}
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(middleware(scope, ignore, ignore))
    assert caught.value is error
    assert events(collector, 1)[0]["status"] == 500


def test_an_error_inside_the_sdk_never_reaches_the_application(
    collector: Collector, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any) -> str:
        raise RuntimeError("sdk")

    monkeypatch.setattr("apiguardian.middleware.route_template", broken)
    client = guard(invoices(), collector)
    assert client.get("/invoices/1").json() == {"id": "1"}
    assert client.get("/invoices/2").status_code == 200


def test_the_event_is_recorded_before_background_tasks_run(collector: Collector) -> None:
    app = FastAPI()
    seen: list[int] = []

    @app.get("/job")
    def job(tasks: BackgroundTasks) -> None:
        tasks.add_task(lambda: seen.append(stats()["captured"]))

    guard(app, collector).get("/job")
    assert seen == [1]


@pytest.mark.parametrize("value", ["false", "0", "off", "no", " OFF "])
def test_kill_switch(collector: Collector, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("API_GUARDIAN_ENABLED", value)
    client = guard(invoices(), collector, enabled=True)
    assert client.get("/invoices/1").status_code == 200
    shutdown()
    assert collector.requests == []
    assert stats()["captured"] == 0


def test_without_a_key_capture_is_off_with_one_warning(
    collector: Collector, caplog: pytest.LogCaptureFixture
) -> None:
    client = guard(invoices(), collector, key=None)
    with caplog.at_level(logging.WARNING, logger="apiguardian"):
        for _ in range(3):
            assert client.get("/invoices/1").status_code == 200
    assert len(caplog.records) == 1
    assert "API_GUARDIAN_KEY" in caplog.text
    assert collector.requests == []


@pytest.mark.parametrize(
    "options", [{"url": "file:///etc/passwd"}, {"key": "bad\nkey"}, {"queue_size": "many"}]
)
def test_invalid_options_switch_capture_off(collector: Collector, options: dict[str, Any]) -> None:
    client = guard(invoices(), collector, **options)
    assert client.get("/invoices/1").status_code == 200
    assert stats()["captured"] == 0


def test_settings_come_from_the_environment(
    collector: Collector, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_GUARDIAN_KEY", KEY)
    monkeypatch.setenv("API_GUARDIAN_URL", collector.url + "/")
    monkeypatch.setenv("API_GUARDIAN_TRUNCATE_IP", "true")
    client = guard(invoices(), collector, key=None, url=None)
    client.get("/invoices/1")
    assert events(collector, 1)[0]["ip"] == "203.0.113.0"
    assert collector.requests[0].headers["x-ingest-key"] == KEY
