"""Tasks of the worker process: `celery -A app.jobs.tasks worker`."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from celery import Task
from celery.exceptions import Reject
from celery.signals import setup_logging, worker_process_shutdown, worker_ready, worker_shutdown

from app.ai.client import ModelClient
from app.ai.provider import create_provider
from app.context import AppContext
from app.core.clock import iso
from app.core.logging import configure_logging
from app.core.problems import is_connection_problem
from app.core.redis import WORKER_TICK_KEY
from app.core.settings import get_settings
from app.demo import traffic
from app.demo.constants import SERVICE_ID
from app.detection.runner import DetectionRunner
from app.ingestion.persist import BatchStore
from app.ingestion.queue import PERSIST_TASK
from app.ingestion.schemas import QueuedBatch
from app.jobs.celery_app import MAINTENANCE_SECONDS, TASK_SECONDS, create_celery
from app.jobs.maintenance import Maintenance
from app.metrics.rollup import record_platform_minutes, rollup_dirty
from app.stream.publisher import StreamPublisher

logger = logging.getLogger(__name__)

app = create_celery(get_settings())

RETRY_SECONDS = 2
MAX_ATTEMPTS = 5
NOTHING_GENERATED = datetime(1970, 1, 1, tzinfo=UTC)


class Runtime:
    """One event loop, one engine and the caches of a worker process."""

    def __init__(self) -> None:
        settings = get_settings()
        self.runner = asyncio.Runner()
        self.ctx = AppContext.create(settings, pool_size=2, max_overflow=1)
        self.store = BatchStore(self.ctx.db, self.ctx.clock)
        self.publisher = StreamPublisher(self.ctx)
        self.detection = DetectionRunner(self.ctx)
        self.maintenance = Maintenance(self.ctx, ModelClient(self.ctx, create_provider(settings)))

    def run[T](self, work: Callable[[], Awaitable[T]], seconds: float = TASK_SECONDS) -> T:
        """Run a coroutine with a limit that also holds where the pool cannot enforce one."""

        async def limited() -> T:
            async with asyncio.timeout(seconds):
                return await work()

        return self.runner.run(limited())

    def close(self) -> None:
        self.runner.run(self.ctx.close())
        self.runner.close()


_runtime: Runtime | None = None


def runtime() -> Runtime:
    """Created with the first task, so after the pool has forked."""
    global _runtime  # noqa: PLW0603 - one per process is the point
    if _runtime is None:
        _runtime = Runtime()
    return _runtime


@setup_logging.connect
def _configure_logging(**_: Any) -> None:
    configure_logging(get_settings().log_level)


@worker_ready.connect
def _start_overdue_work(**_: Any) -> None:
    """The host may have slept for days; do not wait for the first interval."""
    app.send_task("maintenance_tick")


@worker_shutdown.connect
@worker_process_shutdown.connect
def _close(**_: Any) -> None:
    global _runtime  # noqa: PLW0603
    if _runtime is not None:
        _runtime.close()
        _runtime = None


@app.task(name=PERSIST_TASK, bind=True, max_retries=MAX_ATTEMPTS)
def persist_batch(self: Task, payload: dict[str, Any]) -> None:
    batch = QueuedBatch.model_validate(payload)
    try:
        runtime().run(lambda: runtime().store.persist(batch))
    except Exception as error:
        if is_connection_problem(error):
            # The batch was accepted, so it goes back to the queue for as long as the database is away.
            logger.warning("database unavailable, batch queued again")
            time.sleep(RETRY_SECONDS)
            raise Reject(error, requeue=True) from error
        raise self.retry(exc=error, countdown=RETRY_SECONDS**self.request.retries) from error


@app.task(name="rollup_dirty")
def rollup() -> None:
    state = runtime()

    async def work() -> None:
        ctx = state.ctx
        services = await rollup_dirty(ctx.db, ctx.clock)
        await record_platform_minutes(ctx.db, ctx.clock)
        await ctx.redis.set(WORKER_TICK_KEY, iso(ctx.clock.now()))
        for service_id in services:
            await state.publisher.metrics(service_id)

    state.run(work)


@app.task(name="detect_due")
def detect_due() -> None:
    state = runtime()

    async def work() -> None:
        # Demo traffic pauses while nobody watches; that is not a loss of traffic.
        generated = await traffic.generated_until(state.ctx) or NOTHING_GENERATED
        await state.detection.run({SERVICE_ID: generated})

    state.run(work)


@app.task(name="demo_tick")
def demo_tick() -> None:
    state = runtime()
    state.run(lambda: traffic.tick(state.ctx, state.store))


@app.task(
    name="maintenance_tick", soft_time_limit=MAINTENANCE_SECONDS + 5, time_limit=MAINTENANCE_SECONDS + 15
)
def maintenance_tick() -> None:
    state = runtime()
    state.run(state.maintenance.tick, MAINTENANCE_SECONDS)
