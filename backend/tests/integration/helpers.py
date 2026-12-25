"""Situations that several tests need."""

from __future__ import annotations

from datetime import datetime

from app.context import AppContext
from app.core.clock import MINUTE
from app.detection.runner import DetectionRunner
from app.metrics.rollup import record_platform_minutes, rollup_dirty

from .conftest import START, Api, Service, batch, event


async def evaluate(ctx: AppContext, runner: DetectionRunner | None = None) -> None:
    """One round of the scheduled tasks."""
    await rollup_dirty(ctx.db, ctx.clock)
    await record_platform_minutes(ctx.db, ctx.clock)
    await (runner or DetectionRunner(ctx)).run()


async def auth_burst(
    api: Api, service: Service, at: datetime = START - 2 * MINUTE, count: int = 60, client: str = "client-1"
) -> None:
    """Failed sign ins; this rule needs no history."""
    failing = event(at, status=401, authenticated=False, client_id=client, route="/login", method="POST")
    response = await api.ingest(service, batch([failing] * count))
    assert response.status_code == 202, response.text
