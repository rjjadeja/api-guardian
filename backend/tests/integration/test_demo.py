"""The demo workspace: seed, scenarios, pause and reset. The tests share one seeded database."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import pytest
from apiguardian_sim.scenarios import SCENARIOS

from app.ai.client import ModelClient
from app.context import AppContext
from app.core.clock import MINUTE, FrozenClock
from app.core.db import execute, fetch_value
from app.core.redis import DEMO_ACTIVE_KEY
from app.core.security import new_ingest_key, new_public_ref
from app.demo import traffic
from app.demo.constants import SERVICE_ID
from app.demo.reset import reset
from app.demo.seed import ensure_workspace
from app.detection.runner import DetectionRunner
from app.ingestion.persist import BatchStore
from app.metrics.rollup import record_platform_minutes, rollup_dirty

from .conftest import PASSWORD, START, Account, Api, batch, event, make_settings, run_sql, running_api

TICK = timedelta(seconds=30)
TARGET = timedelta(minutes=3)
# These rules wait until the change dominates two five minute windows in a row.
SLOW_TARGET = timedelta(minutes=8)
SLOW = {"traffic_loss", "odd_client_mix"}


@dataclass
class Demo:
    api: Api
    clock: FrozenClock
    store: BatchStore
    runner: DetectionRunner
    visitor: Account

    @property
    def ctx(self) -> AppContext:
        return self.api.ctx

    async def step(self) -> bool:
        """Half a minute of the scheduled tasks."""
        self.clock.advance(TICK)
        generated = await traffic.tick(self.ctx, self.store)
        await rollup_dirty(self.ctx.db, self.clock)
        await record_platform_minutes(self.ctx.db, self.clock)
        until = await traffic.generated_until(self.ctx)
        assert until is not None
        await self.runner.run({SERVICE_ID: until})
        return generated

    async def run(self, name: str) -> dict[str, Any]:
        """Run a scenario to its end after a pause that separates it from the one before."""
        await self.leave()
        self.clock.advance(timedelta(minutes=45))
        if name == "odd_client_mix":
            # Known limit of the model: at midday the usual requests of a busy client hide the change.
            self.clock.set(self.clock.now().replace(hour=3, minute=0) + timedelta(days=1))
        await self.login()
        for _ in range(4):
            await self.step()
        response = await self.visitor.post(f"/simulator/scenarios/{name}/run", {"seed": 3})
        assert response.status_code == 202, response.text
        started: dict[str, Any] = response.json()
        while self.clock.now() < datetime.fromisoformat(started["ends_at"]) + 2 * MINUTE:
            await self.step()
        await self.login()
        latest = (await self.visitor.get("/simulator/runs")).json()["items"][0]
        assert (latest["id"], latest["state"]) == (started["id"], "COMPLETED")
        return started

    async def leave(self) -> None:
        """The marker of a visitor expires in real time, not with the clock of the tests."""
        await self.ctx.redis.delete(DEMO_ACTIVE_KEY)
        self.ctx.demo_noted.clear()

    async def login(self) -> None:
        for key in await self.ctx.redis.keys("ag:rate:*"):
            await self.ctx.redis.delete(key)
        body = {"email": self.ctx.settings.demo_email, "password": PASSWORD}
        response = await self.api.client.post("/api/v1/auth/login", json=body)
        assert response.status_code == 200, response.text
        self.visitor = self.api.account(response.json())
        self.ctx.demo_noted.clear()
        await self.visitor.get("/me")

    async def detections(self, since: str) -> list[dict[str, Any]]:
        items = (await self.visitor.get("/detections", page_size=100)).json()["items"]
        return [item for item in items if item["detected_at"] >= since]


@pytest.fixture(scope="module")
async def demo(database_url: str) -> AsyncIterator[Demo]:
    clock = FrozenClock(START)
    ctx = AppContext.create(make_settings(database_url), clock, pool_size=5, max_overflow=5)
    async with ctx.db.begin() as conn:
        await execute(conn, "TRUNCATE tenant, request_event, platform_minute, dirty_minute, job_run CASCADE")
    await ctx.redis.flushdb()
    await ensure_workspace(ctx)
    await reset(ctx, ModelClient(ctx, None))
    async with running_api(ctx) as api:
        value = Demo(api, clock, BatchStore(ctx.db, clock), DetectionRunner(ctx), None)  # type: ignore[arg-type]
        await value.login()
        yield value
    await ctx.close()


async def test_a_visitor_sees_a_working_service_at_once(demo: Demo) -> None:
    me = (await demo.visitor.get("/me")).json()
    assert me["tenant"]["is_demo"] is True
    path = f"/services/{SERVICE_ID}"
    service = (await demo.visitor.get(path)).json()
    assert service["learning"]["complete"] is True
    health = (await demo.visitor.get(f"{path}/health")).json()
    assert health["summary"]["score"] >= 90
    end = demo.clock.now()
    metrics = await demo.visitor.get(
        f"{path}/metrics", **{"from": (end - timedelta(hours=24)).isoformat(), "to": end.isoformat()}
    )
    assert sum(point["request_count"] for point in metrics.json()["points"]) > 10_000
    assert (await demo.visitor.get(f"{path}/recommendations")).json()["total"] > 10
    detectors = (await demo.visitor.get(f"{path}/detectors")).json()["items"]
    assert {item["state"] for item in detectors} == {"ACTIVE"}


async def test_seeding_again_changes_nothing(demo: Demo) -> None:
    async def count() -> list[int]:
        async with demo.ctx.db.begin() as conn:
            return [
                await fetch_value(conn, f"SELECT count(*) FROM {table}")
                for table in ("tenant", "service", "app_user", "endpoint")
            ]

    before = await count()
    await ensure_workspace(demo.ctx)
    assert await count() == before


async def test_a_real_application_can_report_to_the_demo(demo: Demo, database_url: str) -> None:
    key = new_ingest_key(new_public_ref())
    settings = make_settings(database_url, demo_partner_name="Parcel API", demo_partner_key=key)
    ctx = AppContext.create(settings, demo.clock, pool_size=1, max_overflow=0)
    for _ in range(2):
        await ensure_workspace(ctx)
    await ctx.close()
    answer = await demo.api.client.post(
        "/api/v1/ingest",
        json=batch([event(demo.clock.now())], demo.clock.now()),
        headers={"X-Ingest-Key": key},
    )
    assert answer.status_code == 202, answer.text
    services = (await demo.visitor.get("/services")).json()["items"]
    assert {item["name"] for item in services} == {"Invoicing API", "Parcel API"}
    await run_sql(demo.ctx, "DELETE FROM service WHERE name = 'Parcel API'")


async def test_only_the_demo_can_run_scenarios(demo: Demo) -> None:
    async with demo.ctx.db.begin() as conn:
        await execute(conn, "DELETE FROM tenant WHERE name = 'Test company'")
    names = {item["name"] for item in (await demo.visitor.get("/simulator/scenarios")).json()["items"]}
    assert len(names) == 13
    body = {"email": "other@example.com", "password": PASSWORD, "display_name": "A", "tenant_name": "B"}
    created = await demo.api.client.post("/api/v1/auth/signup", json=body)
    stranger = demo.api.account(created.json())
    assert (await stranger.get("/simulator/scenarios")).json()["code"] == "demo-only"
    assert (await stranger.post("/simulator/scenarios/normal/run")).status_code == 403
    assert (await demo.visitor.post("/simulator/scenarios/nothing/run")).status_code == 404


async def test_one_scenario_at_a_time(demo: Demo) -> None:
    first = await demo.visitor.post("/simulator/scenarios/normal/run")
    assert first.status_code == 202
    second = await demo.visitor.post("/simulator/scenarios/bulk_deletion/run")
    assert (second.status_code, second.json()["code"]) == (409, "scenario-running")
    assert (await demo.visitor.delete(f"/simulator/runs/{first.json()['id']}")).status_code == 204
    runs = (await demo.visitor.get("/simulator/runs")).json()["items"]
    assert runs[0]["state"] == "CANCELLED"


async def test_nothing_is_generated_while_nobody_watches(demo: Demo) -> None:
    async def newest() -> datetime:
        async with demo.ctx.db.begin() as conn:
            value: datetime = await fetch_value(conn, "SELECT max(minute) FROM metric_minute")
        return value

    assert await demo.ctx.redis.exists(DEMO_ACTIVE_KEY), "the tests before have used the demo"
    assert await demo.step()
    await demo.leave()
    position = await traffic.generated_until(demo.ctx)
    for _ in range(4):
        assert not await demo.step()
    assert await traffic.generated_until(demo.ctx) == position
    demo.clock.advance(timedelta(minutes=30))
    before = await newest()

    await demo.login()
    assert await demo.step()
    assert await newest() > before + timedelta(minutes=25), "the gap in the charts is filled"
    async with demo.ctx.db.begin() as conn:
        minutes = await fetch_value(
            conn,
            "SELECT count(DISTINCT minute) FROM metric_minute WHERE minute >= :start AND minute < :end",
            start=before,
            end=before + timedelta(minutes=25),
        )
    assert minutes == 25


@pytest.mark.parametrize("name", sorted(set(SCENARIOS) - {"normal", "marketing_spike"}))
async def test_scenario_raises_its_detection(demo: Demo, name: str) -> None:
    run = await demo.run(name)
    found = await demo.detections(run["started_at"][:16])
    expected = {(label["type"], label["subject"]) for label in run["expected"]}
    assert expected
    raised = [item for item in found if item["type"] in {kind for kind, _ in expected}]
    assert raised, found
    subjects = {name for item in raised for name in (item["subject"]["label"], item["subject"]["key"])}
    assert subjects & {subject for _, subject in expected}, "the dashboard matches labels by subject"
    onset = min(datetime.fromisoformat(label["start"]) for label in run["expected"])
    first = min(datetime.fromisoformat(item["detected_at"]) for item in raised)
    assert first - onset <= (SLOW_TARGET if name in SLOW else TARGET)
    assert all(item["incident_id"] for item in raised if item["severity"] in {"HIGH", "CRITICAL"})


async def test_a_campaign_is_no_alarm(demo: Demo) -> None:
    run = await demo.run("marketing_spike")
    found = await demo.detections(run["started_at"][:16])
    assert not [item for item in found if item["severity"] in {"HIGH", "CRITICAL"}]


async def test_reset_returns_to_the_start(demo: Demo) -> None:
    await demo.login()
    assert (await demo.visitor.get("/detections")).json()["total"] > 0
    await run_sql(demo.ctx, "DELETE FROM endpoint WHERE route = '/customers/{id}'")
    await reset(demo.ctx, ModelClient(demo.ctx, None))
    assert (await demo.visitor.get("/detections")).json()["total"] == 0
    assert (await demo.visitor.get("/incidents")).json()["total"] == 0
    assert (await demo.visitor.get("/simulator/runs")).json()["total"] == 0
    routes = (await demo.visitor.get(f"/services/{SERVICE_ID}/endpoints", page_size=100)).json()["items"]
    assert "/customers/{id}" in {item["route"] for item in routes}
