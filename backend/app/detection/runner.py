"""Evaluation of all minutes that are due, one transaction per service and minute."""

from __future__ import annotations

import logging
from collections import OrderedDict
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from app.context import AppContext
from app.core.clock import MINUTE, floor_minute
from app.core.db import Conn, Row, execute, fetch_all, fetch_one, try_lock
from app.detection import baseline_jobs as jobs
from app.detection import baseline_repository
from app.detection.baseline import BaselineTable
from app.detection.engine import Outcome, evaluate
from app.detection.outlier_model import LIBRARY_VERSION, InvalidModelError, ModelScorer
from app.detection.sql_store import SqlRollupStore
from app.detection.state_repository import SqlStateStore
from app.detection.thresholds import effective_thresholds
from app.detection.types import EndpointInfo, ServiceContext
from app.metrics.health import service_state
from app.metrics.repository import learning_progress
from app.metrics.rollup import pending_until, rollup_dirty
from app.metrics.service import LEARNING_MINUTES, LEARNING_REQUESTS
from app.stream.publisher import StreamPublisher

logger = logging.getLogger(__name__)

MAX_AGE = timedelta(minutes=15)
LATE_WINDOWS = 15
RETRY_BASELINE = timedelta(hours=1)
SILENT_SERVICE = timedelta(days=2)
MODELS_CACHED = 4
ROLLUPS_BEFORE_EVALUATION = 5

ACTIVE_SERVICES = """
SELECT s.*, t.is_demo FROM service s JOIN tenant t ON t.id = s.tenant_id
WHERE s.last_event_at >= :since ORDER BY s.id
"""


async def active_services(conn: Conn, now: datetime, age: timedelta = SILENT_SERVICE) -> list[Row]:
    return list(await fetch_all(conn, ACTIVE_SERVICES, since=now - age))


class DetectionRunner:
    def __init__(self, ctx: AppContext) -> None:
        self._ctx = ctx
        self._publisher = StreamPublisher(ctx)
        self._attempts: dict[tuple[UUID, str, int], datetime] = {}
        self._models: OrderedDict[UUID, tuple[UUID, ModelScorer | None]] = OrderedDict()
        self._states: dict[UUID, tuple[bool, str]] = {}

    async def run(self, complete_until: Mapping[UUID, datetime] | None = None) -> None:
        """Evaluate every active service. An error in one does not stop the others.

        `complete_until` limits services whose traffic is not complete up to the current time.
        """
        async with self._ctx.db.begin() as conn:
            services = await active_services(conn, self._ctx.clock.now())
        for service in services:
            try:
                limit = (complete_until or {}).get(service["id"])
                await self.run_service(service["id"], limit)
            except Exception:
                logger.exception("evaluation failed", extra={"service_id": str(service["id"])})

    async def run_service(self, service_id: UUID, complete_until: datetime | None = None) -> None:
        now = self._ctx.clock.now()
        grace = timedelta(seconds=self._ctx.settings.detection_grace_seconds)
        last = floor_minute(now - MINUTE - grace)
        if complete_until is not None:
            last = min(last, floor_minute(complete_until) - MINUTE)
        await self._roll_up(service_id, last)
        service = await self._prepare(service_id, now)
        if service is None:
            return
        await self._evaluate_late(service_id, service["reeval_from"], service["detection_watermark"])
        minute = floor_minute(max(service["first_event_at"], now - MAX_AGE))
        if service["detection_watermark"] is not None:
            minute = max(minute, service["detection_watermark"] + MINUTE)
        while minute <= last:
            if not await self._evaluate_minute(service_id, minute, late=False):
                return
            minute += MINUTE

    async def _roll_up(self, service_id: UUID, last: datetime) -> None:
        for _ in range(ROLLUPS_BEFORE_EVALUATION):
            async with self._ctx.db.begin() as conn:
                pending = await pending_until(conn, service_id, last)
            if not pending or not await rollup_dirty(self._ctx.db, self._ctx.clock, service_id):
                return

    async def _prepare(self, service_id: UUID, now: datetime) -> Row | None:
        """Finish the learning phase when its conditions are met, and announce a change of state."""
        async with self._ctx.db.begin() as conn:
            service = await _service(conn, service_id)
            if service is None or service["first_event_at"] is None:
                return None
            if service["learning_completed_at"] is None and await self._has_learned(conn, service, now):
                await execute(
                    conn,
                    "UPDATE service SET learning_completed_at = :now WHERE id = :id",
                    id=service_id,
                    now=now,
                )
                settings = self._ctx.settings
                await jobs.refresh_general(
                    conn,
                    service_id,
                    timedelta(days=settings.baseline_history_days),
                    timedelta(days=settings.client_retention_days),
                    now,
                )
                service = await _service(conn, service_id)
                assert service is not None
        state = (
            service["learning_completed_at"] is not None,
            service_state(service["first_event_at"], service["last_event_at"], now),
        )
        if self._states.get(service_id) != state:
            self._states[service_id] = state
            await self._publisher.status(service)
        return service

    async def _has_learned(self, conn: Conn, service: Row, now: datetime) -> bool:
        if now - service["first_event_at"] < timedelta(hours=self._ctx.settings.learning_hours):
            return False
        progress = await learning_progress(conn, service["id"])
        return bool(progress["requests"] >= LEARNING_REQUESTS and progress["minutes"] >= LEARNING_MINUTES)

    async def _evaluate_late(
        self, service_id: UUID, start: datetime | None, watermark: datetime | None
    ) -> None:
        if start is None:
            return
        if watermark is not None:
            for number in range(LATE_WINDOWS):
                minute = start + number * MINUTE
                if minute > watermark:
                    break
                if not await self._evaluate_minute(service_id, minute, late=True):
                    return
        async with self._ctx.db.begin() as conn:
            # An even earlier minute may have arrived meanwhile; then the next run starts there.
            await execute(
                conn,
                "UPDATE service SET reeval_from = NULL WHERE id = :id AND reeval_from = :start",
                id=service_id,
                start=start,
            )

    async def _evaluate_minute(self, service_id: UUID, minute: datetime, *, late: bool) -> bool:
        """Evaluate the window that ends with `minute`. False means that another worker is at it."""
        now = self._ctx.clock.now()
        window_end = minute + MINUTE
        async with self._ctx.db.begin() as conn:
            if not await try_lock(conn, f"detect:{service_id}"):
                return False
            service = await _service(conn, service_id)
            if service is None:
                return False
            watermark = service["detection_watermark"]
            if not late and watermark is not None and watermark >= minute:
                return True
            context = await self._context(conn, service, minute, now)
            outcome = await evaluate(
                context,
                SqlRollupStore(conn, service_id),
                SqlStateStore(conn, service["tenant_id"], service_id, now),
                window_end,
                now,
                late=late,
            )
            if not late:
                await execute(
                    conn,
                    "UPDATE service SET detection_watermark = :minute WHERE id = :id",
                    id=service_id,
                    minute=minute,
                )
        await self._publish(service_id, outcome)
        return True

    async def _context(self, conn: Conn, service: Row, minute: datetime, now: datetime) -> ServiceContext:
        service_id = service["id"]
        if not service["has_seeded_baselines"]:
            await self._ensure_baselines(conn, service_id, minute, now)
        endpoints = await fetch_all(conn, "SELECT * FROM endpoint WHERE service_id = :id", id=service_id)
        week = jobs.slots_of(minute)[0][1]
        baselines = await baseline_repository.load_baselines(
            conn, service_id, week, now - jobs.BASELINE_LIFETIME
        )
        learned = service["learning_completed_at"]
        return ServiceContext(
            endpoints={row["id"]: _endpoint(row) for row in endpoints},
            baselines=BaselineTable(baselines, minute),
            thresholds=await effective_thresholds(conn, service_id),
            model=await self._model(conn, service_id) if learned else None,
            learning_completed_at=learned,
        )

    async def _ensure_baselines(self, conn: Conn, service_id: UUID, minute: datetime, now: datetime) -> None:
        """Compute baselines that are missing for this hour. Without enough history try again later."""
        untried = [
            (scope, slot)
            for scope, slot in jobs.slots_of(minute)
            if now - self._attempts.get((service_id, scope, slot), now - 2 * RETRY_BASELINE) > RETRY_BASELINE
        ]
        if not untried:
            return
        missing = await jobs.outdated_slots(conn, service_id, untried, now, jobs.SLOT_AGE)
        if missing:
            history = timedelta(days=self._ctx.settings.baseline_history_days)
            await jobs.compute_slots(conn, service_id, missing, history, now)
        for scope, slot in untried:
            self._attempts[service_id, scope, slot] = now

    async def _model(self, conn: Conn, service_id: UUID) -> ModelScorer | None:
        newest = await jobs.newest_model(conn, service_id)
        if newest is None or newest["library_version"] != LIBRARY_VERSION:
            return None
        cached = self._models.get(service_id)
        if cached is None or cached[0] != newest["id"]:
            key = self._ctx.settings.app_encryption_key.get_secret_value()
            try:
                model = await jobs.load_model(conn, newest["id"], key)
            except InvalidModelError:
                logger.exception("model with a wrong signature ignored")
                model = None
            cached = (newest["id"], ModelScorer(model) if model else None)
            self._models[service_id] = cached
        self._models.move_to_end(service_id)
        while len(self._models) > MODELS_CACHED:
            self._models.popitem(last=False)
        return cached[1]

    async def _publish(self, service_id: UUID, outcome: Outcome) -> None:
        if outcome.is_empty:
            return
        created = {detection.id: "created" for detection in outcome.changes.created}
        updated = {
            detection.id: "resolved" if detection.status == "RESOLVED" else "updated"
            for detection in [*outcome.incidents.touched, *outcome.changes.updated.values()]
        }
        await self._publisher.detections(service_id, {**updated, **created})
        incidents = outcome.incidents
        actions = {
            incident.id: action
            for incident, action in (
                (incidents.updated, "updated"),
                (incidents.opened, "opened"),
                (incidents.closed, "closed"),
            )
            if incident is not None
        }
        await self._publisher.incidents(service_id, actions)


async def _service(conn: Conn, service_id: UUID) -> Row | None:
    return await fetch_one(
        conn,
        """SELECT s.*, EXISTS (SELECT 1 FROM baseline b WHERE b.service_id = s.id AND b.is_seeded)
             AS has_seeded_baselines
           FROM service s WHERE s.id = :id""",
        id=service_id,
    )


def _endpoint(row: Row) -> EndpointInfo:
    values: dict[str, Any] = {name: row[name] for name in EndpointInfo.__dataclass_fields__}
    return EndpointInfo(**values)
