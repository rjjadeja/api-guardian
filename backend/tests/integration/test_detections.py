"""Detections and incidents over HTTP: life cycle, triage, feedback and late data."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from app.context import AppContext
from app.core.clock import MINUTE, FrozenClock
from app.detection.runner import DetectionRunner
from app.detection.thresholds import decay

from .conftest import START, Account, Api, Rows, Service, batch, event
from .helpers import auth_burst, evaluate


async def only(owner: Account, path: str, **params: Any) -> dict[str, Any]:
    items = (await owner.get(path, **params)).json()["items"]
    assert len(items) == 1, items
    found: dict[str, Any] = items[0]
    return found


class TestLifeCycle:
    async def test_from_events_to_a_closed_incident(
        self, api: Api, owner: Account, service: Service, clock: FrozenClock, ctx: AppContext
    ) -> None:
        runner = DetectionRunner(ctx)
        await auth_burst(api, service)
        await evaluate(ctx, runner)
        found = await only(owner, "/detections")
        assert (found["type"], found["severity"], found["status"]) == ("AUTH_FAILURE_BURST", "MEDIUM", "OPEN")
        assert (found["observed_value"], found["threshold_value"]) == (60, 30)
        assert found["title"].endswith("flagged for review")
        incident = await only(owner, "/incidents", state="ACTIVE")
        assert incident["id"] == found["incident_id"]
        assert (await owner.get(f"/services/{service.id}")).json()["active_incident_id"] == incident["id"]

        await evaluate(ctx, runner)
        assert (await owner.get("/detections")).json()["total"] == 1, "a second run changes nothing"

        for _ in range(25):
            clock.advance(MINUTE)
            await evaluate(ctx, runner)
        await owner.renew()
        detail = (await owner.get(f"/incidents/{incident['id']}")).json()
        assert detail["state"] == "CLOSED"
        assert [entry["kind"] for entry in detail["timeline"]] == ["DETECTION", "RECOVERY", "CLOSED"]
        assert detail["detections"][0]["ended_at"] is not None
        full = (await owner.get(f"/detections/{found['id']}")).json()
        # The burst stays in the window for five minutes.
        assert len(full["evidence"]) == 5
        assert full["evidence"][0]["rows"][0]["auth_failure_count"] == 60

    async def test_high_error_share_uses_the_learned_level(
        self, api: Api, owner: Account, service: Service, clock: FrozenClock, ctx: AppContext
    ) -> None:
        """Baselines are computed from the stored history when a window needs them."""
        # The same hour of the week before; the window to judge ends in the hour from 11 to 12.
        clock.set(START - timedelta(days=7))
        times = [clock.now() - n * MINUTE for n in range(1, 61) for _ in range(8)]
        await api.ingest(service, batch([event(ts) for ts in times]))
        await evaluate(ctx)
        clock.set(START + MINUTE)
        await api.ingest(
            service, batch([event(START - MINUTE, status=500 if n % 2 else 200) for n in range(120)])
        )
        await evaluate(ctx)
        await owner.renew()
        found = await only(owner, "/detections", type="ERROR_SPIKE")
        assert (found["variant"], found["severity"], found["baseline_scope"]) == (
            "5xx",
            "CRITICAL",
            "HOUR_OF_WEEK",
        )
        assert found["subject"]["label"] == "GET /invoices/{id}"
        incident = (await owner.get(f"/incidents/{found['incident_id']}")).json()
        assert incident["first_degraded_endpoint"]["route"] == "/invoices/{id}"
        assert {"TRAFFIC_CHANGE", "FIRST_DEGRADATION"} <= {entry["kind"] for entry in incident["timeline"]}
        health = (await owner.get(f"/services/{service.id}/health")).json()
        assert health["penalties"]["incident"] == 20
        assert health["summary"]["label"] == "UNHEALTHY"


class TestTriage:
    async def test_changes_of_status(self, api: Api, owner: Account, service: Service) -> None:
        await auth_burst(api, service)
        await evaluate(api.ctx)
        found = await only(owner, "/detections")
        path = f"/detections/{found['id']}"
        result = (await owner.patch(path, {"status": "ACKNOWLEDGED", "note": "looking"})).json()["detection"]
        assert (result["status"], result["triage_note"], result["triaged_by"]) == (
            "ACKNOWLEDGED",
            "looking",
            "Test person",
        )
        result = (await owner.patch(path, {"status": "RESOLVED"})).json()["detection"]
        assert (result["resolution_reason"], result["triage_note"]) == ("USER", "looking")
        assert (await only(owner, "/incidents"))["state"] == "CLOSED"
        response = await owner.patch(path, {"status": "ACKNOWLEDGED"})
        assert (response.status_code, response.json()["code"]) == (409, "invalid-transition")
        for body in ({}, {"status": "GONE"}, {"status": "OPEN", "note": "x" * 1001}):
            assert (await owner.patch(path, body)).status_code == 422

    async def test_false_positive_raises_the_threshold(
        self, api: Api, owner: Account, service: Service, clock: FrozenClock, ctx: AppContext
    ) -> None:
        """35 failures are reported at first, and no longer after the feedback for this service."""
        other = await api.service(owner, "Other")
        for target in (service, other):
            await auth_burst(api, target, count=35)
        await evaluate(ctx)
        found = await only(owner, "/detections", service_id=str(service.id))
        body = (await owner.patch(f"/detections/{found['id']}", {"status": "FALSE_POSITIVE"})).json()
        assert (body["detector"]["effective_value"], body["detector"]["false_positive_count"]) == (37.5, 1)
        assert (await only(owner, "/incidents", service_id=str(service.id)))["state"] == "DISMISSED"

        clock.advance(timedelta(minutes=40))
        await owner.renew()
        for target in (service, other):
            await auth_burst(api, target, clock.now() - 2 * MINUTE, 35, "client-2")
        await evaluate(ctx)
        assert (await owner.get("/detections", service_id=str(service.id))).json()["total"] == 1
        assert (await owner.get("/detections", service_id=str(other.id))).json()["total"] == 2

        body = (await owner.patch(f"/detections/{found['id']}", {"status": "OPEN"})).json()
        assert body["detector"]["effective_value"] == 30

    async def test_feedback_expires(
        self, api: Api, owner: Account, service: Service, clock: FrozenClock, ctx: AppContext
    ) -> None:
        await auth_burst(api, service)
        await evaluate(ctx)
        found = await only(owner, "/detections")
        await owner.patch(f"/detections/{found['id']}", {"status": "FALSE_POSITIVE"})
        clock.advance(timedelta(days=91))
        async with ctx.db.begin() as conn:
            await decay(conn, clock.now())
        fresh = await api.client.post(
            "/api/v1/auth/login",
            json={"email": await _email(owner, ctx), "password": "correct horse battery"},
        )
        items = (await api.account(fresh.json()).get(f"/services/{service.id}/detectors")).json()["items"]
        assert {d["false_positive_count"] for d in items} == {0}

    async def test_manual_threshold(self, api: Api, owner: Account, service: Service) -> None:
        path = f"/services/{service.id}/detectors/AUTH_FAILURE_BURST"
        body = (await owner.patch(path, {"manual_value": 80})).json()
        assert (body["manual_value"], body["effective_value"], body["default_value"]) == (80, 80, 30)
        await auth_burst(api, service)
        await evaluate(api.ctx)
        assert (await owner.get("/detections")).json()["total"] == 0
        for value in (14, 91, "x"):
            assert (await owner.patch(path, {"manual_value": value})).status_code == 422
        assert (await owner.patch(path, {"manual_value": None})).json()["effective_value"] == 30


async def _email(owner: Account, ctx: AppContext) -> str:
    from .conftest import one

    return str((await one(ctx, "SELECT email FROM app_user WHERE id = :id", id=owner.user_id))["email"])


class TestLateData:
    async def test_late_requests_correct_a_detection(
        self, api: Api, owner: Account, service: Service, ctx: AppContext
    ) -> None:
        """The failures looked like the only traffic of the client until its other requests arrived."""
        await auth_burst(api, service, count=40)
        await evaluate(ctx)
        found = await only(owner, "/detections")
        await api.ingest(service, batch([event(START - 2 * MINUTE)] * 200))
        await evaluate(ctx)
        detail = (await owner.get(f"/detections/{found['id']}")).json()
        assert (detail["status"], detail["resolution_reason"]) == ("RESOLVED", "LATE_DATA")
        assert detail["evidence"] == []
        assert (await only(owner, "/incidents"))["state"] == "CLOSED"

    async def test_late_failures_are_found(
        self, api: Api, owner: Account, service: Service, clock: FrozenClock, ctx: AppContext
    ) -> None:
        await api.ingest(service, batch([event(START - 2 * MINUTE)]))
        await evaluate(ctx)
        clock.advance(8 * MINUTE)
        await evaluate(ctx)
        await auth_burst(api, service, START - 2 * MINUTE)
        await evaluate(ctx)
        found = await only(owner, "/detections")
        assert found["onset_at"] == "2026-01-14T11:58:00Z"


class TestFilters:
    async def test_filters(self, api: Api, owner: Account, service: Service) -> None:
        for number in range(3):
            await auth_burst(api, service, count=40 + 40 * number, client=f"client-{number}")
        await evaluate(api.ctx)

        async def total(**params: Any) -> int:
            response = await owner.get("/detections", **params)
            assert response.status_code == 200, response.text
            return int(response.json()["total"])

        # Three clients, and the address they share.
        assert await total() == 4
        assert await total(severity="HIGH") == 2
        assert await total(severity=["HIGH", "MEDIUM"]) == 4
        assert await total(type="ERROR_SPIKE") == 0
        assert await total(status="RESOLVED") == 0
        assert await total(**{"from": (START + MINUTE).isoformat()}) == 0
        assert len((await owner.get("/detections", page_size=2)).json()["items"]) == 2
        assert (await owner.get("/detections", type="NOPE")).status_code == 422
        assert (await owner.get("/incidents", state="NOPE")).status_code == 422


async def test_two_workers_do_not_evaluate_twice(
    api: Api, owner: Account, service: Service, ctx: AppContext, rows: Rows
) -> None:
    import asyncio

    await auth_burst(api, service)
    await asyncio.gather(*(evaluate(ctx) for _ in range(4)))
    await evaluate(ctx)
    assert (await owner.get("/detections")).json()["total"] == 1
    assert (await rows("SELECT count(*) AS n FROM incident"))[0]["n"] == 1


async def test_a_failing_service_does_not_stop_the_others(
    api: Api, owner: Account, service: Service, ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = await api.service(owner, "Other")
    for target in (service, other):
        await auth_burst(api, target)
    runner = DetectionRunner(ctx)
    original = runner.run_service

    async def run(service_id: Any, limit: Any = None) -> None:
        if service_id == service.id:
            raise RuntimeError
        await original(service_id, limit)

    monkeypatch.setattr(runner, "run_service", run)
    await evaluate(ctx, runner)
    assert (await only(owner, "/detections"))["service_id"] == str(other.id)
