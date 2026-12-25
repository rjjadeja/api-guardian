"""The ingestion endpoint: keys, malformed input, limits and a queue that is away."""

from __future__ import annotations

import gzip
import json
import time
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

from app.context import AppContext
from app.core.clock import MINUTE
from app.core.redis import QUEUE_KEY, STORAGE_FULL_KEY, WindowCounter, create_redis
from app.ingestion.persist import MAX_ENDPOINTS

from .conftest import START, Account, Api, Rows, Service, batch, event, make_settings, running_api

RECENT = START - MINUTE


async def send(api: Api, key: str, content: bytes, **headers: str) -> Any:
    names = {name.replace("_", "-"): value for name, value in headers.items()}
    return await api.client.post(
        "/api/v1/ingest",
        content=content,
        headers={"X-Ingest-Key": key, "Content-Type": "application/json", **names},
    )


class TestKeys:
    async def test_missing_or_unknown_key(self, api: Api, service: Service) -> None:
        for key in ("", "agk_k3v9x2m7q4ab_test", "x" * 500):
            response = await send(api, key, b"{}")
            assert (response.status_code, response.json()["code"]) == (401, "invalid-ingest-key")

    async def test_revoked_key(self, api: Api, owner: Account, service: Service) -> None:
        assert (await api.ingest(service, batch([event(RECENT)]))).status_code == 202
        keys = (await owner.get(f"/services/{service.id}/keys")).json()["items"]
        assert keys[0]["last_used_at"] is not None
        assert "key" not in keys[0]
        assert (await owner.delete(f"/services/{service.id}/keys/{keys[0]['id']}")).status_code == 204
        assert (await api.ingest(service, batch([event(RECENT)]))).status_code == 401
        keys = (await owner.get(f"/services/{service.id}/keys")).json()["items"]
        assert keys[0]["revoked_at"] is not None

    async def test_key_of_another_service(self, api: Api, owner: Account, service: Service) -> None:
        other = await api.service(owner, "Shipping")
        response = await api.ingest(service, batch([event(RECENT)], service_ref=other.ref))
        assert (response.status_code, response.json()["code"]) == (403, "key-service-mismatch")
        assert (await api.ingest(service, batch([event(RECENT)], service_ref=service.ref))).status_code == 202


class TestMalformedBatches:
    @pytest.mark.parametrize(
        ("content", "status", "code"),
        [
            (b"", 400, "malformed-json"),
            (b"{", 400, "malformed-json"),
            (b"[" * 100_000, 400, "malformed-json"),
            (b"\xff\xfe", 400, "malformed-json"),
            (b"[]", 422, "validation-error"),
            (b"null", 422, "validation-error"),
            (b"{}", 422, "validation-error"),
            (b'{"events": []}', 422, "validation-error"),
            (b" " * (512 * 1024 + 1), 413, "payload-too-large"),
        ],
    )
    async def test_body(self, api: Api, service: Service, content: bytes, status: int, code: str) -> None:
        response = await send(api, service.key, content)
        assert (response.status_code, response.json()["code"]) == (status, code)

    async def test_too_many_events(self, api: Api, service: Service) -> None:
        response = await api.ingest(service, batch([event(RECENT)] * 501))
        assert (response.status_code, response.json()["code"]) == (413, "too-many-events")

    async def test_media_type_and_encoding(self, api: Api, service: Service) -> None:
        for headers in ({"Content_Type": "text/plain"}, {"Content_Encoding": "br"}):
            assert (await send(api, service.key, b"{}", **headers)).status_code == 415

    async def test_compressed(self, api: Api, service: Service) -> None:
        body = gzip.compress(json.dumps(batch([event(RECENT)] * 100)).encode())
        response = await send(api, service.key, body, Content_Encoding="gzip")
        assert response.json()["accepted"] == 100

    async def test_broken_or_exploding_compression(self, api: Api, service: Service) -> None:
        bomb = gzip.compress(b" " * 50_000_000)
        assert len(bomb) < 512 * 1024
        for body, status in ((b"nothing", 400), (gzip.compress(b"{}")[:-4], 400), (bomb, 413)):
            assert (await send(api, service.key, body, Content_Encoding="gzip")).status_code == status

    async def test_chunked_body_is_limited_too(self, api: Api, service: Service) -> None:
        async def chunks() -> AsyncIterator[bytes]:
            for _ in range(600):
                yield b" " * 1024

        response = await api.client.post(
            "/api/v1/ingest",
            content=chunks(),
            headers={"X-Ingest-Key": service.key, "Content-Type": "application/json"},
        )
        assert response.status_code == 413


class TestEvents:
    async def test_bad_events_do_not_block_good_ones(self, api: Api, service: Service, rows: Rows) -> None:
        wrong: list[Any] = [
            event(START - timedelta(hours=25)),
            event(START + timedelta(minutes=6)),
            event(RECENT, status=99),
            event(RECENT, method="BREW"),
            event(RECENT, route="/a?token=1"),
            event(RECENT, latency_ms=-1),
            event(RECENT, ip="not an address"),
            event(RECENT, client_id="a b"),
            {**event(RECENT), "ts": 1_700_000_000},
            {**event(RECENT), "ts": "2026-01-14T12:00:00"},
            "text",
            None,
            {},
        ]
        response = await api.ingest(service, batch([event(RECENT), *wrong, event(START + 4 * MINUTE)]))
        assert response.status_code == 202
        body = response.json()
        assert (body["accepted"], body["rejected"]) == (2, len(wrong))
        assert [(e["index"], e["field"], e["code"]) for e in body["errors"][:4]] == [
            (1, "ts", "ts_too_old"),
            (2, "ts", "ts_in_future"),
            (3, "status", "invalid"),
            (4, "method", "invalid"),
        ]
        assert (await rows("SELECT count(*) AS n FROM request_event"))[0]["n"] == 2

    async def test_unknown_fields_are_dropped_and_counted(
        self, api: Api, service: Service, rows: Rows
    ) -> None:
        body = batch([event(RECENT, body="secret", headers={"authorization": "x"})], extra=1)
        assert (await api.ingest(service, body)).json()["ignored_fields"] == 2
        assert "secret" not in str(await rows("SELECT * FROM request_event"))

    async def test_nothing_valid(self, api: Api, service: Service) -> None:
        response = await api.ingest(service, batch([event(RECENT, status=0)] * 30))
        assert (response.status_code, response.json()["code"]) == (422, "no-valid-events")
        assert len(response.json()["errors"]) == 20

    async def test_identifiers_in_routes_are_replaced(self, api: Api, service: Service, rows: Rows) -> None:
        routes = ["/a/17", "/a/0b8c5c1e-6f5e-4f0e-9a3e-0f6f6c1d2a10", "/a/0123456789abcdef", "/a/v2"]
        await api.ingest(service, batch([event(RECENT, route=route) for route in routes]))
        stored = await rows("SELECT route FROM endpoint ORDER BY route")
        assert [row["route"] for row in stored] == ["/a/v2", "/a/{id}"]

    async def test_surplus_routes_are_collected(self, api: Api, service: Service, rows: Rows) -> None:
        for first in range(0, MAX_ENDPOINTS + 100, 300):
            await api.ingest(
                service, batch([event(RECENT, route=f"/r{n}-x") for n in range(first, first + 300)])
            )
        found = await rows(
            "SELECT count(*) AS n, count(*) FILTER (WHERE route = '__other__') AS o FROM endpoint"
        )
        assert found[0]["o"] == 1
        assert found[0]["n"] == MAX_ENDPOINTS + 1
        assert (await rows("SELECT count(*) AS n FROM request_event"))[0]["n"] == 600


class TestLimits:
    async def test_batches_per_minute(self, database_url: str, ctx: AppContext) -> None:
        limited = AppContext.create(make_settings(database_url, ingest_batches_per_minute=2), ctx.clock)
        async with running_api(limited) as api:
            service = await api.service(await api.signup())
            codes = [(await api.ingest(service, batch([event(RECENT)]))).status_code for _ in range(3)]
            assert codes == [202, 202, 429]
        await limited.close()

    async def test_full_queue(self, database_url: str, ctx: AppContext) -> None:
        limited = AppContext.create(make_settings(database_url, ingest_queue_max=2), ctx.clock)
        async with running_api(limited) as api:
            service = await api.service(await api.signup())
            await ctx.redis.rpush(QUEUE_KEY, "1", "2")  # type: ignore[misc]
            response = await api.ingest(service, batch([event(RECENT)]))
            assert (response.status_code, response.json()["code"]) == (503, "queue-unavailable")
            assert response.headers["retry-after"] == "10"
            await ctx.redis.delete(QUEUE_KEY)
            assert (await api.ingest(service, batch([event(RECENT)]))).status_code == 202
        await limited.close()

    async def test_full_storage(self, api: Api, service: Service) -> None:
        await api.ctx.redis.set(STORAGE_FULL_KEY, "1")
        response = await api.ingest(service, batch([event(RECENT)]))
        assert (response.status_code, response.json()["code"]) == (503, "storage-limit")


class TestRedisUnavailable:
    async def test_fast_answer_and_recovery(
        self, api: Api, owner: Account, service: Service, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The client gets 503 at once and its next attempt works when Redis is back."""
        body = batch([event(RECENT)], batch_id=str(uuid4()))
        gone = create_redis("redis://127.0.0.1:9/0")
        with monkeypatch.context() as patch:
            patch.setattr(api.ctx, "redis", gone)
            patch.setattr(api.ctx, "counter", WindowCounter(gone))
            started = time.monotonic()
            response = await api.ingest(service, body)
            assert time.monotonic() - started < 3
            assert (response.status_code, response.json()["code"]) == (503, "queue-unavailable")
            assert response.headers["retry-after"] == "10"
            assert (await owner.get("/services")).status_code == 200, "the dashboard still works"
            health = await api.client.get("/health")
            assert (health.status_code, health.json()["status"], health.json()["redis"]) == (
                200,
                "degraded",
                "down",
            )
        await gone.aclose()
        assert (await api.ingest(service, body)).status_code == 202

    async def test_failing_broker(self, api: Api, service: Service, monkeypatch: pytest.MonkeyPatch) -> None:
        async def fail(_: Any) -> None:
            raise RuntimeError("broker")

        monkeypatch.setattr(api.publisher, "publish", fail)
        assert (await api.ingest(service, batch([event(RECENT)]))).status_code == 503
