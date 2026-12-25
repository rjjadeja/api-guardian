"""Scheduled jobs: order, failure, partitions, retention and the storage limit."""

from __future__ import annotations

from datetime import UTC, date, timedelta

import pytest

from app.ai.client import ModelClient
from app.context import AppContext
from app.core.clock import MINUTE, FrozenClock
from app.core.db import try_lock
from app.core.redis import DEMO_ACTIVE_KEY, STORAGE_FULL_KEY
from app.jobs.maintenance import DAY, HOUR, RETRY_AFTER, Job, Maintenance

from .conftest import START, Api, Rows, Service, batch, event, one, run_sql
from .helpers import auth_burst, evaluate

PARTITIONS = """SELECT right(c.relname, 8) AS day FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
                WHERE i.inhparent = 'request_event'::regclass ORDER BY 1"""


@pytest.fixture
def maintenance(ctx: AppContext) -> Maintenance:
    return Maintenance(ctx, ModelClient(ctx, None))


async def job(maintenance: Maintenance, name: str) -> None:
    assert await maintenance.run_job(next(job for job in maintenance.jobs if job.name == name))


async def drain(maintenance: Maintenance) -> list[str]:
    names = []
    while (name := await maintenance.tick()) is not None:
        names.append(name)
        assert len(names) <= len(maintenance.jobs), "a job is due again at once"
    return names


class TestSchedule:
    async def test_each_job_runs_once_and_again_when_due(
        self, api: Api, service: Service, maintenance: Maintenance, clock: FrozenClock
    ) -> None:
        await api.ingest(service, batch([event(START)]))
        assert sorted(await drain(maintenance)) == sorted(job.name for job in maintenance.jobs)
        clock.advance(HOUR)
        hourly = {job.name for job in maintenance.jobs if job.interval == HOUR}
        assert set(await drain(maintenance)) == hourly

    async def test_failure_is_recorded_and_does_not_block_the_others(
        self, maintenance: Maintenance, clock: FrozenClock, ctx: AppContext
    ) -> None:
        async def fail(_: Maintenance) -> None:
            raise RuntimeError("broken")

        async def work(_: Maintenance) -> None:
            return

        maintenance.jobs = (Job("first", DAY, fail), Job("second", HOUR, work))
        with pytest.raises(RuntimeError):
            await maintenance.tick()
        assert (await one(ctx, "SELECT * FROM job_run WHERE name = 'first'"))["last_error"] == "RuntimeError"
        assert await maintenance.tick() == "second"
        assert await maintenance.tick() is None
        clock.advance(RETRY_AFTER)
        maintenance.jobs = (Job("first", DAY, work),)
        assert await maintenance.tick() == "first"
        assert (await one(ctx, "SELECT * FROM job_run WHERE name = 'first'"))["last_error"] is None

    async def test_a_job_runs_in_one_worker_only(self, maintenance: Maintenance, ctx: AppContext) -> None:
        maintenance.jobs = maintenance.jobs[:1]
        async with ctx.db.begin() as other:
            assert await try_lock(other, "job:partitions")
            assert await maintenance.tick() is None
        assert await maintenance.tick() == "partitions"

    async def test_demo_reset_waits_for_visitors_but_not_for_ever(
        self, maintenance: Maintenance, ctx: AppContext, clock: FrozenClock
    ) -> None:
        maintenance.jobs = tuple(job for job in maintenance.jobs if job.name == "demo_reset")
        await run_sql(
            ctx, "INSERT INTO job_run (name, last_success_at) VALUES ('demo_reset', :now)", now=START
        )
        await ctx.redis.set(DEMO_ACTIVE_KEY, "1")
        clock.advance(DAY + HOUR)
        assert await maintenance.tick() is None
        clock.advance(DAY)
        assert await maintenance.tick() == "demo_reset"


class TestPartitions:
    async def test_days_ahead_and_retention_across_midnight(
        self, api: Api, service: Service, maintenance: Maintenance, clock: FrozenClock, rows: Rows,
        ctx: AppContext,
    ) -> None:  # fmt: skip
        clock.advance(timedelta(hours=11, minutes=58))
        before_midnight = clock.now()
        await job(maintenance, "partitions")
        clock.advance(4 * MINUTE)
        body = batch([event(before_midnight), event(clock.now())], sent_at=clock.now())
        assert (await api.ingest(service, body)).status_code == 202
        await evaluate(ctx)
        found = await rows("SELECT minute, request_count FROM metric_minute ORDER BY minute")
        assert [(row["minute"].day, row["request_count"]) for row in found] == [(14, 1), (15, 1)]

        today = clock.now().astimezone(UTC).date()
        clock.advance(timedelta(days=ctx.settings.raw_retention_days - 1))
        await job(maintenance, "partitions")
        await job(maintenance, "retention")
        days = {row["day"] for row in await rows(PARTITIONS)}
        assert f"{today:%Y%m%d}" in days, "the oldest day that has to be kept"
        assert f"{today - timedelta(days=1):%Y%m%d}" not in days
        latest = clock.now().astimezone(UTC).date()
        assert {f"{latest + timedelta(days=n):%Y%m%d}" for n in range(4)} <= days
        # Charts outlive the raw events.
        assert len(await rows("SELECT 1 FROM metric_minute")) == 2


class TestRetention:
    async def test_old_rows_go_and_new_rows_stay(
        self, api: Api, service: Service, maintenance: Maintenance, clock: FrozenClock, rows: Rows,
        ctx: AppContext,
    ) -> None:  # fmt: skip
        await auth_burst(api, service)
        await evaluate(ctx)
        for _ in range(25):
            clock.advance(MINUTE)
            await evaluate(ctx)
        tables = (
            "metric_minute",
            "client_minute",
            "platform_minute",
            "detection",
            "incident",
            "ingest_batch",
        )

        async def filled() -> set[str]:
            return {table for table in tables if await rows(f"SELECT 1 FROM {table} LIMIT 1")}

        assert await filled() == set(tables)
        settings = ctx.settings
        steps = sorted(
            {
                (timedelta(hours=48), "ingest_batch"),
                (timedelta(days=settings.client_retention_days), "client_minute"),
                (timedelta(days=settings.rollup_retention_days), "metric_minute"),
                (timedelta(days=settings.rollup_retention_days), "platform_minute"),
                (timedelta(days=settings.incident_retention_days), "detection"),
                (timedelta(days=settings.incident_retention_days), "incident"),
            }
        )
        started = clock.now()
        for age in sorted({age for age, _ in steps}):
            clock.advance(started + age - HOUR - clock.now())
            await job(maintenance, "retention")
            assert await filled() == {table for limit, table in steps if limit >= age}
            clock.advance(2 * HOUR)
            await job(maintenance, "retention")
            assert await filled() == {table for limit, table in steps if limit > age}


class TestStorage:
    async def test_limit_stops_and_restarts_ingestion(
        self, api: Api, service: Service, maintenance: Maintenance, ctx: AppContext, rows: Rows,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:  # fmt: skip
        size = 0.0

        async def measured(_: Maintenance) -> float:
            return size

        monkeypatch.setattr(Maintenance, "_size_mb", measured)
        await maintenance.partitions()
        old = START.date() - timedelta(days=5)
        await run_sql(
            ctx,
            f"""CREATE TABLE IF NOT EXISTS request_event_{old:%Y%m%d} PARTITION OF request_event
                FOR VALUES FROM ('{old}') TO ('{old + timedelta(days=1)}')""",
        )
        await job(maintenance, "storage_check")
        assert await self._oldest(rows) <= old

        size = ctx.settings.storage_soft_limit_mb + 1
        await job(maintenance, "storage_check")
        assert await self._oldest(rows) == START.date() - timedelta(days=1)
        assert (await api.ingest(service, batch([event(START)]))).status_code == 202

        size = float(ctx.settings.storage_hard_limit_mb)
        await job(maintenance, "storage_check")
        assert (await api.ingest(service, batch([event(START)]))).status_code == 503
        assert await ctx.redis.ttl(STORAGE_FULL_KEY) > 0

        size = 1.0
        await job(maintenance, "storage_check")
        assert (await api.ingest(service, batch([event(START)]))).status_code == 202

    @staticmethod
    async def _oldest(rows: Rows) -> date:
        day = (await rows(PARTITIONS))[0]["day"]
        return date(int(day[:4]), int(day[4:6]), int(day[6:]))

    async def test_real_size(self, maintenance: Maintenance) -> None:
        assert 1 < await maintenance._size_mb() < 500
