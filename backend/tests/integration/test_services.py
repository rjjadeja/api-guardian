"""Isolation of workspaces, empty states, pagination and the published contract."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from app.context import AppContext
from app.core.clock import MINUTE, FrozenClock
from app.detection.runner import DetectionRunner
from app.metrics.rollup import record_platform_minutes, rollup_dirty

from ..contract import document, operations, parameters
from .conftest import START, Account, Api, Rows, Service, batch, event
from .helpers import auth_burst, evaluate


class TestContract:
    async def test_every_operation_exists(self, api: Api) -> None:
        served = {
            (method, path.removeprefix("/api/v1")): operation["operationId"]
            for path, item in api.app.openapi()["paths"].items()
            for method, operation in item.items()
        }
        assert served == operations()

    async def test_parameters(self, api: Api) -> None:
        published, served = parameters(document()), parameters(api.app.openapi())
        for name, expected in published.items():
            # Read by the body reader, and published as a security scheme.
            special = {("header", "content-encoding"), ("header", "x-ingest-key")}
            assert served[name] - special == expected - special, name

    async def test_unknown_address_and_method(self, api: Api) -> None:
        response = await api.client.get("/api/v1/nothing")
        assert (response.status_code, response.json()["code"]) == (404, "not-found")
        assert response.headers["content-type"] == "application/problem+json"
        assert (await api.client.put("/api/v1/me")).status_code == 405

    async def test_errors_do_not_reveal_internals(
        self, api: Api, owner: Account, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def fail(*_: Any) -> None:
            raise RuntimeError("secret detail")

        monkeypatch.setattr("app.services.service.list_services", fail)
        response = await owner.get("/services")
        assert (response.status_code, response.json()["code"]) == (500, "internal-error")
        assert "secret" not in response.text


class TestIsolation:
    async def test_nothing_of_another_workspace_is_visible(
        self, api: Api, owner: Account, service: Service, clock: FrozenClock
    ) -> None:
        await auth_burst(api, service)
        await evaluate(api.ctx)
        detection = (await owner.get("/detections")).json()["items"][0]
        incident = (await owner.get("/incidents")).json()["items"][0]
        endpoint = (await owner.get(f"/services/{service.id}/endpoints")).json()["items"][0]
        key = (await owner.get(f"/services/{service.id}/keys")).json()["items"][0]
        stranger = await api.signup()
        root = f"/services/{service.id}"
        requests: list[tuple[str, str, Any]] = [
            *(("GET", root + part, None) for part in (
                "", "/keys", "/health", "/metrics", "/stream", "/endpoints", "/detectors", "/recommendations",
            )),
            ("PATCH", root, {"name": "x"}),
            ("DELETE", root, None),
            ("POST", f"{root}/keys", {"name": "x"}),
            ("DELETE", f"{root}/keys/{key['id']}", None),
            ("PATCH", f"{root}/detectors/TRAFFIC_SPIKE", {"manual_value": 7}),
            ("GET", f"/endpoints/{endpoint['id']}", None),
            ("PATCH", f"/endpoints/{endpoint['id']}", {"is_public": True}),
            ("GET", f"/detections/{detection['id']}", None),
            ("PATCH", f"/detections/{detection['id']}", {"status": "RESOLVED"}),
            ("GET", f"/incidents/{incident['id']}", None),
            ("POST", f"/incidents/{incident['id']}/report", {}),
            ("PATCH", f"/users/{owner.user_id}", {"role": "VIEWER"}),
            ("DELETE", f"/users/{owner.user_id}", None),
        ]  # fmt: skip
        for method, path, body in requests:
            response = await stranger.request(method, path, json=body)
            assert response.status_code == 404, f"{method} {path}"
        for path in ("/services", "/detections", "/incidents"):
            assert (await stranger.get(path)).json()["total"] == 0
        for path in ("/detections", "/incidents"):
            assert (await stranger.get(path, service_id=str(service.id))).json()["total"] == 0
        assert (await stranger.get("/users")).json()["total"] == 1

    async def test_everything_needs_a_token(self, api: Api) -> None:
        public = {"signup", "login", "refreshSession", "logout", "getHealth", "ingestBatch"}
        for (method, path), name in operations().items():
            if name in public:
                continue
            filled = path.replace("{detector}", "TRAFFIC_SPIKE").replace("{endpoint_id}", "1")
            for part in ("service_id", "key_id", "user_id", "detection_id", "incident_id", "run_id"):
                filled = filled.replace(f"{{{part}}}", "0b8c5c1e-6f5e-4f0e-9a3e-0f6f6c1d2a10")
            response = await api.client.request(method, f"/api/v1{filled.replace('{name}', 'normal')}")
            assert response.status_code == 401, name


class TestEmptyService:
    async def test_waiting_for_data(
        self, api: Api, owner: Account, service: Service, clock: FrozenClock
    ) -> None:
        shown = (await owner.get(f"/services/{service.id}")).json()
        assert shown["health"]["state"] == "WAITING_FOR_DATA"
        assert shown["health"]["score"] is None
        assert shown["learning"]["complete"] is False
        for _ in range(3):
            clock.advance(MINUTE)
            await evaluate(api.ctx)
        assert (await owner.get("/detections")).json() == {
            "page": 1,
            "page_size": 20,
            "total": 0,
            "items": [],
        }
        root = f"/services/{service.id}"
        assert (await owner.get(f"{root}/health")).json()["summary"]["state"] == "WAITING_FOR_DATA"
        assert (await owner.get(f"{root}/endpoints")).json()["total"] == 0
        assert (await owner.get(f"{root}/recommendations")).json()["items"] == []
        states = {d["type"]: d["state"] for d in (await owner.get(f"{root}/detectors")).json()["items"]}
        assert states.pop("CROSS_TENANT_ACCESS") == "NOT_CONFIGURED"
        assert set(states.values()) == {"INSUFFICIENT_DATA"}
        assert len(states) == 11

    async def test_silence_and_return(
        self, api: Api, owner: Account, service: Service, clock: FrozenClock
    ) -> None:
        await api.ingest(service, batch([event(START - MINUTE)] * 50))
        await evaluate(api.ctx)
        summary = (await owner.get(f"/services/{service.id}/health")).json()["summary"]
        assert (summary["state"], summary["score"], summary["requests_per_minute"]) == ("OK", 100, 10)
        clock.advance(timedelta(minutes=12))
        summary = (await owner.get(f"/services/{service.id}/health")).json()["summary"]
        assert (summary["state"], summary["score"]) == ("NO_RECENT_DATA", None)


class TestServices:
    async def test_life_of_a_service(self, api: Api, owner: Account, rows: Rows) -> None:
        service = await api.service(owner)
        await api.ingest(service, batch([event(START - MINUTE)]))
        renamed = await owner.patch(f"/services/{service.id}", {"environment": "staging"})
        assert (renamed.json()["name"], renamed.json()["environment"]) == ("Billing", "staging")
        assert (await owner.delete(f"/services/{service.id}")).status_code == 204
        assert (await owner.get(f"/services/{service.id}")).status_code == 404
        for table in ("ingest_key", "endpoint", "dirty_minute"):
            assert (await rows(f"SELECT count(*) AS n FROM {table}"))[0]["n"] == 0, table

    @pytest.mark.parametrize(
        "body",
        [
            {},
            {"name": ""},
            {"name": "x" * 101},
            {"name": "a\x00"},
            {"name": "x", "environment": "moon"},
            {"name": "x", "other": 1},
            [],
            "x",
        ],
    )
    async def test_invalid_input(self, owner: Account, body: Any) -> None:
        response = await owner.post("/services", body)
        assert (response.status_code, response.json()["code"]) == (422, "validation-error")

    async def test_pages(self, api: Api, owner: Account) -> None:
        for number in range(5):
            assert (await owner.post("/services", {"name": f"Service {number}"})).status_code == 201
        page = (await owner.get("/services", page=2, page_size=2)).json()
        assert (page["total"], page["page"], len(page["items"])) == (5, 2, 2)
        assert (await owner.get("/services", page=9, page_size=2)).json()["items"] == []
        for params in ({"page": 0}, {"page_size": 0}, {"page_size": 101}, {"page": "x"}, {"page": 10**30}):
            assert (await owner.get("/services", **params)).status_code == 422, params


class TestMetrics:
    async def test_series(self, api: Api, owner: Account, service: Service, clock: FrozenClock) -> None:
        events = [
            event(START - MINUTE, latency_ms=ms, status=500 if ms > 95 else 200) for ms in range(1, 101)
        ]
        await api.ingest(service, batch(events))
        await rollup_dirty(api.ctx.db, clock)
        await record_platform_minutes(api.ctx.db, clock)
        start = START.replace(second=0)
        body = (
            await owner.get(
                f"/services/{service.id}/metrics",
                **{"from": (start - 10 * MINUTE).isoformat(), "to": (start + MINUTE).isoformat()},
            )
        ).json()
        assert len(body["points"]) == 11
        full = [point for point in body["points"] if point["request_count"]]
        assert [(p["request_count"], p["count_5xx"], p["covered"]) for p in full] == [(100, 5, True)]
        assert full[0]["p95_ms"] == pytest.approx(95, rel=0.1)
        gap = body["points"][0]
        assert (gap["covered"], gap["request_count"], gap["p95_ms"]) == (False, 0, None)

    async def test_limits_of_the_range(self, owner: Account, service: Service) -> None:
        path = f"/services/{service.id}/metrics"
        for change in (
            {"from": START.isoformat(), "to": (START - MINUTE).isoformat()},
            {"from": (START - timedelta(days=60)).isoformat(), "to": START.isoformat(), "step": 60},
            {"step": 61},
            {"from": "yesterday"},
        ):
            assert (await owner.get(path, **change)).status_code == 422, change

    async def test_endpoint_of_another_service(self, api: Api, owner: Account, service: Service) -> None:
        other = await api.service(owner, "Other")
        await api.ingest(other, batch([event(START - MINUTE)]))
        endpoint = (await owner.get(f"/services/{other.id}/endpoints")).json()["items"][0]
        response = await owner.get(f"/services/{service.id}/metrics", endpoint=endpoint["id"])
        assert response.status_code == 404


class TestInventory:
    async def test_flags_and_filters(
        self, api: Api, owner: Account, service: Service, ctx: AppContext
    ) -> None:
        minute = START - MINUTE
        await api.ingest(
            service,
            batch(
                [
                    *[event(minute, route="/open", credentials_present=False, authenticated=None)] * 30,
                    *[event(minute, route="/100%_safe", method="POST", status=201)] * 10,
                    event(minute, route="/plain", status=500),
                ]
            ),
        )
        await rollup_dirty(ctx.db, ctx.clock)
        path = f"/services/{service.id}/endpoints"

        async def routes(**params: Any) -> list[str]:
            response = await owner.get(path, **params)
            assert response.status_code == 200, response.text
            return [item["route"] for item in response.json()["items"]]

        assert await routes() == ["/100%_safe", "/open", "/plain"]
        assert await routes(sort="-requests_24h") == ["/open", "/100%_safe", "/plain"]
        assert await routes(flag="exposed") == ["/open"]
        assert await routes(q="%_") == ["/100%_safe"]
        assert await routes(q="a_") == []
        assert await routes(method="POST") == ["/100%_safe"]
        assert await routes(flag="new") == []
        found = {item["route"]: item for item in (await owner.get(path)).json()["items"]}
        assert found["/plain"]["error_ratio_24h"] == 1
        change = {"is_public": True, "is_sensitive": True, "is_documented": True}
        updated = await owner.patch(f"/endpoints/{found['/open']['id']}", change)
        assert (updated.json()["is_exposed"], updated.json()["is_sensitive"]) == (False, True)
        assert await routes(flag="exposed") == []
        assert await routes(flag="sensitive") == ["/open"]
        assert await routes(flag="undocumented") == ["/100%_safe", "/plain"]
        assert (await owner.get("/endpoints/99999")).status_code == 404
        assert (await owner.patch(f"/endpoints/{found['/open']['id']}", {})).status_code == 422


class TestLearning:
    async def test_no_outliers_and_new_endpoints_before_the_end(
        self, api: Api, owner: Account, service: Service, clock: FrozenClock, ctx: AppContext
    ) -> None:
        runner = DetectionRunner(ctx)
        for hour in range(3):
            clock.set(START + timedelta(hours=hour))
            minute = clock.now() - 2 * MINUTE
            odd = [
                event(minute, route=f"/x{n % 40}", status=422, method="GET" if n % 9 else "DELETE")
                for n in range(60)
            ]
            await api.ingest(service, batch(odd))
            await evaluate(ctx, runner)
        await owner.renew()
        types = {d["type"] for d in (await owner.get("/detections")).json()["items"]}
        assert not types & {"BEHAVIOURAL_OUTLIER", "NEW_ENDPOINT", "TRAFFIC_SPIKE", "QUIET_ENDPOINT"}
        assert (await owner.get(f"/services/{service.id}")).json()["learning"]["complete"] is False

    async def test_enough_time_and_data(
        self, api: Api, owner: Account, service: Service, clock: FrozenClock, ctx: AppContext
    ) -> None:
        runner = DetectionRunner(ctx)
        await api.ingest(service, batch([event(START - 2 * MINUTE)]))
        clock.set(START + timedelta(hours=25))
        # Time alone is not enough.
        await api.ingest(service, batch([event(clock.now() - 2 * MINUTE)]))
        await evaluate(ctx, runner)
        await owner.renew()
        assert (await owner.get(f"/services/{service.id}")).json()["learning"]["complete"] is False
        for part in range(5):
            times = [clock.now() - (10 + part * 80 + n % 80) * MINUTE for n in range(400)]
            await api.ingest(service, batch([event(ts) for ts in times]))
        while await rollup_dirty(ctx.db, clock):
            pass
        await evaluate(ctx, runner)
        learning = (await owner.get(f"/services/{service.id}")).json()["learning"]
        assert learning["complete"] is True, learning
        await api.ingest(service, batch([event(clock.now(), route="/brand-new")] * 8))
        clock.advance(2 * MINUTE)
        await evaluate(ctx, runner)
        types = [d["type"] for d in (await owner.get("/detections")).json()["items"]]
        assert types == ["NEW_ENDPOINT"]
