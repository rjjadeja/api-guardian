"""Jobs that keep data, baselines and models in shape. One overdue job runs per tick."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.ai.client import ModelClient
from app.context import AppContext
from app.core.db import Conn, Row, execute, fetch_all, fetch_value, try_lock
from app.core.redis import DEMO_ACTIVE_KEY, STORAGE_FULL_KEY
from app.demo.constants import SERVICE_ID
from app.demo.repository import demo_service_exists
from app.demo.reset import reset
from app.detection import baseline_jobs, thresholds
from app.detection.runner import active_services
from app.ingestion.repository import ensure_partition, partition_name
from app.recommendations import service as recommendations
from app.recommendations.repository import sample_rates

logger = logging.getLogger(__name__)

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
RETRY_AFTER = timedelta(minutes=30)
CHUNK = 5_000
MEGABYTE = 1024 * 1024
HARD_SHARE = 0.9
MIN_RAW_DAYS = 2
BATCH_RETENTION = timedelta(hours=48)
AI_RETENTION = timedelta(days=30)
TOKEN_RETENTION = timedelta(days=7)
NEVER = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Job:
    name: str
    interval: timedelta
    run: Callable[[Maintenance], Awaitable[None]]


class Maintenance:
    def __init__(self, ctx: AppContext, client: ModelClient) -> None:
        self.ctx = ctx
        self.client = client
        self.jobs: tuple[Job, ...] = (
            Job("partitions", HOUR, Maintenance.partitions),
            *((Job("demo_reset", DAY, Maintenance.demo_reset),) if ctx.settings.demo_mode else ()),
            Job("storage_check", HOUR, Maintenance.storage_check),
            Job("baselines", HOUR, Maintenance.baselines),
            Job("train_models", HOUR, Maintenance.train_models),
            Job("rate_samples", 6 * HOUR, Maintenance.rate_samples),
            Job("recommendations", DAY, Maintenance.recommendations),
            Job("retention", DAY, Maintenance.retention),
            Job("feedback_decay", DAY, Maintenance.feedback_decay),
        )

    @property
    def _history(self) -> timedelta:
        return timedelta(days=self.ctx.settings.baseline_history_days)

    async def tick(self) -> str | None:
        """Run the most overdue job and return its name."""
        now = self.ctx.clock.now()
        async with self.ctx.db.begin() as conn:
            runs = {row["name"]: row for row in await fetch_all(conn, "SELECT * FROM job_run")}
        due = []
        for job in self.jobs:
            overdue = _overdue(job, runs.get(job.name), now)
            if overdue is not None and not await self._postponed(job, overdue):
                due.append((overdue, job))
        if not due:
            return None
        job = max(due, key=lambda item: item[0])[1]
        return job.name if await self.run_job(job) else None

    async def _postponed(self, job: Job, overdue: timedelta) -> bool:
        """Do not take the demo away from somebody who is using it, but for no longer than a day."""
        if job.name != "demo_reset" or overdue > DAY:
            return False
        return bool(await self.ctx.redis.exists(DEMO_ACTIVE_KEY))

    async def run_job(self, job: Job) -> bool:
        """Run one job unless another worker does. Errors are recorded and raised."""
        db, now = self.ctx.db, self.ctx.clock.now()
        async with db.begin() as guard:
            if not await try_lock(guard, f"job:{job.name}"):
                return False
            async with db.begin() as conn:
                await _record(conn, job.name, "last_started_at = :now", now=now)
            try:
                await job.run(self)
            except BaseException as error:
                async with db.begin() as conn:
                    await _record(conn, job.name, "last_error = :error", error=type(error).__name__)
                raise
            async with db.begin() as conn:
                await _record(
                    conn, job.name, "last_success_at = :now, last_error = NULL", now=self.ctx.clock.now()
                )
        logger.info("maintenance job finished", extra={"job": job.name})
        return True

    async def _services(self) -> list[Row]:
        """Active services with a history of their own; the demo history is synthetic."""
        async with self.ctx.db.begin() as conn:
            return [s for s in await active_services(conn, self.ctx.clock.now()) if s["id"] != SERVICE_ID]

    async def partitions(self) -> None:
        today = self.ctx.clock.now().astimezone(UTC).date()
        for offset in range(-1, 4):
            async with self.ctx.db.begin() as conn:
                await ensure_partition(conn, today + timedelta(days=offset))

    async def baselines(self) -> None:
        now = self.ctx.clock.now()
        slots = baseline_jobs.slots_of(baseline_jobs.next_hour(now))
        clients = timedelta(days=self.ctx.settings.client_retention_days)
        for service in await self._services():
            async with self.ctx.db.begin() as conn:
                await baseline_jobs.compute_slots(conn, service["id"], slots, self._history, now)
            async with self.ctx.db.begin() as conn:
                if await baseline_jobs.general_is_outdated(conn, service["id"], now):
                    await baseline_jobs.refresh_general(conn, service["id"], self._history, clients, now)

    async def train_models(self) -> None:
        now = self.ctx.clock.now()
        key = self.ctx.settings.app_encryption_key.get_secret_value()
        history = timedelta(days=self.ctx.settings.client_retention_days)
        for service in await self._services():
            if service["learning_completed_at"] is None:
                continue
            async with self.ctx.db.begin() as conn:
                if await baseline_jobs.model_is_outdated(conn, service["id"], now):
                    await baseline_jobs.train_model(conn, service["id"], history, now, key)

    async def rate_samples(self) -> None:
        midnight = self.ctx.clock.now().astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        for service in await self._services():
            for start in (midnight - DAY, midnight):
                async with self.ctx.db.begin() as conn:
                    await sample_rates(conn, service["id"], start.date(), start, start + DAY)

    async def recommendations(self) -> None:
        now = self.ctx.clock.now()
        for service in await self._services():
            await recommendations.recompute(
                self.ctx.db, self.client, service["tenant_id"], service["id"], now
            )

    async def feedback_decay(self) -> None:
        async with self.ctx.db.begin() as conn:
            await thresholds.decay(conn, self.ctx.clock.now())

    async def demo_reset(self) -> None:
        async with self.ctx.db.begin() as conn:
            exists = await demo_service_exists(conn)
        if exists:
            await reset(self.ctx, self.client)

    async def retention(self) -> None:
        settings, now = self.ctx.settings, self.ctx.clock.now()
        await self.drop_partitions(settings.raw_retention_days)
        rollups = now - timedelta(days=settings.rollup_retention_days)
        clients = now - timedelta(days=settings.client_retention_days)
        incidents = now - timedelta(days=settings.incident_retention_days)
        for table, condition, before in (
            ("metric_minute", "minute < :before", rollups),
            ("platform_minute", "minute < :before", rollups),
            ("endpoint_client_rate_day", "day < CAST(:before AS timestamptz)::date", rollups),
            ("client_minute", "minute < :before", clients),
            ("client_route_minute", "minute < :before", clients),
            ("ingest_batch", "persisted_at < :before", now - BATCH_RETENTION),
            ("baseline", "computed_at < :before", now - baseline_jobs.BASELINE_LIFETIME),
            ("detection", "ended_at < :before", incidents),
            ("incident", "closed_at < :before", incidents),
            ("ai_requests", "created_at < :before", now - AI_RETENTION),
            ("ai_cache", "created_at < :before", now - AI_RETENTION),
            ("refresh_token", "expires_at < :before", now - TOKEN_RETENTION),
        ):
            await self._delete(table, condition, before)

    async def _delete(self, table: str, condition: str, before: datetime) -> None:
        """Delete in small transactions, so that locks stay short."""
        while True:
            async with self.ctx.db.begin() as conn:
                deleted = await execute(
                    conn,
                    f"""DELETE FROM {table} WHERE ctid = ANY(ARRAY(
                          SELECT ctid FROM {table} WHERE {condition} LIMIT {CHUNK}))""",
                    before=before,
                )
            if deleted < CHUNK:
                return

    async def drop_partitions(self, days: int) -> None:
        """Keep today and the `days - 1` days before it."""
        oldest = self.ctx.clock.now().astimezone(UTC).date() - timedelta(days=days - 1)
        async with self.ctx.db.begin() as conn:
            rows = await fetch_all(
                conn,
                """SELECT c.relname AS name FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
                   WHERE i.inhparent = 'request_event'::regclass AND c.relname < :oldest ORDER BY 1""",
                oldest=partition_name(oldest),
            )
        for row in rows:
            async with self.ctx.db.begin() as conn:
                await execute(conn, f"DROP TABLE IF EXISTS {row['name']}")

    async def storage_check(self) -> None:
        settings = self.ctx.settings
        size = await self._size_mb()
        if size > settings.storage_soft_limit_mb:
            logger.warning("storage above the soft limit", extra={"size_mb": round(size)})
            await self.drop_partitions(MIN_RAW_DAYS)
            size = await self._size_mb()
        if size > HARD_SHARE * settings.storage_hard_limit_mb:
            logger.error("ingestion stopped, storage almost full", extra={"size_mb": round(size)})
            # Expires, so that ingestion does not stay blocked when the worker is gone.
            await self.ctx.redis.set(STORAGE_FULL_KEY, "1", ex=int((2 * HOUR).total_seconds()))
        else:
            await self.ctx.redis.delete(STORAGE_FULL_KEY)

    async def _size_mb(self) -> float:
        async with self.ctx.db.begin() as conn:
            size = await fetch_value(conn, "SELECT pg_database_size(current_database())")
        return float(size) / MEGABYTE


def _overdue(job: Job, row: Row | None, now: datetime) -> timedelta | None:
    """How long the job is overdue, or None when it is not due or has just failed."""
    if row is None:
        return now - NEVER
    success, started = row["last_success_at"] or NEVER, row["last_started_at"] or NEVER
    if started > success and now - started < RETRY_AFTER:
        return None
    overdue: timedelta = now - success - job.interval
    return overdue if overdue >= timedelta(0) else None


async def _record(conn: Conn, name: str, change: str, **params: object) -> None:
    await execute(conn, "INSERT INTO job_run (name) VALUES (:name) ON CONFLICT DO NOTHING", name=name)
    await execute(conn, f"UPDATE job_run SET {change} WHERE name = :name", name=name, **params)
