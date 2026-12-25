"""The dashboard is served from another origin."""

from __future__ import annotations

from typing import Any

import pytest

from .conftest import Account, Api, Service

ORIGIN = "http://localhost:5183"
STREAM = "/api/v1/services/00000000-0000-0000-0000-000000000000/stream"


def items(value: str) -> set[str]:
    return {item.strip().lower() for item in value.split(",")}


@pytest.mark.parametrize("path", ["/health", "/api/v1/services", STREAM])
async def test_browser_may_ask(api: Api, path: str) -> None:
    wanted = {
        "Origin": ORIGIN,
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "authorization,content-type,last-event-id",
    }
    allowed = await api.client.options(path, headers=wanted)
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == ORIGIN
    assert {"authorization", "content-type", "last-event-id"} <= items(
        allowed.headers["access-control-allow-headers"]
    )
    other = await api.client.options(path, headers={**wanted, "Origin": "https://other.example"})
    assert other.status_code == 400
    assert "access-control-allow-origin" not in other.headers


def check(headers: Any) -> None:
    assert headers["access-control-allow-origin"] == ORIGIN
    assert items(headers["access-control-expose-headers"]) == {"retry-after", "x-request-id"}
    assert headers["x-request-id"]


async def test_browser_may_read_answers_and_errors(
    api: Api, owner: Account, service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = {**owner.headers, "Origin": ORIGIN}
    api.app.state.stream_hub.shut_down()
    for path, status in {
        "/health": 200,
        "/api/v1/services": 200,
        f"/api/v1/services/{service.id}/stream": 200,
        STREAM: 404,
    }.items():
        response = await api.client.get(path, headers=headers)
        assert response.status_code == status
        check(response.headers)

    async def fail(*_: Any) -> None:
        raise RuntimeError

    monkeypatch.setattr("app.services.service.list_services", fail)
    response = await api.client.get("/api/v1/services", headers=headers)
    assert response.status_code == 500
    check(response.headers)
