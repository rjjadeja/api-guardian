"""Scenarios that visitors of the demo workspace can start."""

from __future__ import annotations

import secrets
from dataclasses import asdict
from datetime import datetime, timedelta
from uuid import UUID

from apiguardian_sim.routes import DORMANT
from apiguardian_sim.scenarios import SCENARIOS

from app.auth.dependencies import Principal
from app.context import AppContext
from app.core.clock import iso
from app.core.db import Conn, Row
from app.core.pagination import Page, PageRequest
from app.core.problems import ProblemError, not_found
from app.demo import repository
from app.demo.scenarios import SLICE, scenario_of, slice_start
from app.demo.schemas import ScenarioList, ScenarioOut, ScenarioRun

STILL_QUIET = timedelta(days=7)
OVERDUE = timedelta(minutes=2)


def require_demo(ctx: AppContext, principal: Principal) -> None:
    if not (principal.is_demo and ctx.settings.demo_mode):
        raise ProblemError("demo-only", "Scenarios can only run in the demo workspace.")


def list_scenarios(ctx: AppContext, principal: Principal) -> ScenarioList:
    require_demo(ctx, principal)
    return ScenarioList(
        items=[
            ScenarioOut.model_validate(
                {
                    "name": scenario.name,
                    "title": scenario.title,
                    "description": scenario.description,
                    "duration_minutes": scenario.live_minutes,
                    "expected_types": scenario.expected_types,
                }
            )
            for scenario in SCENARIOS.values()
        ]
    )


def _run_out(row: Row) -> ScenarioRun:
    return ScenarioRun.model_validate(dict(row))


async def start(ctx: AppContext, principal: Principal, name: str, seed: int | None) -> ScenarioRun:
    require_demo(ctx, principal)
    if name not in SCENARIOS:
        raise not_found("The scenario")
    now = ctx.clock.now()
    begin = slice_start(now) + SLICE
    seed = secrets.randbelow(2**31) if seed is None else seed
    async with ctx.db.begin() as conn:
        if not await repository.demo_service_exists(conn):
            raise ProblemError("scenario-unavailable", "The demo service is not set up yet.")
        active = await repository.running(conn)
        if active is not None and active["ends_at"] + OVERDUE < now:
            await repository.finish(conn, active["id"], "COMPLETED")
        if name == "dormant_endpoint":
            await _require_dormant(conn, now)
        scenario = scenario_of(name, seed, begin, await repository.earlier_runs(conn, name, begin))
        expected = [
            {**asdict(label), "start": iso(label.start), "end": iso(label.end)}
            for label in scenario.expected()
        ]
        row = await repository.insert_run(conn, name, seed, principal.user_id, begin, scenario.end, expected)
    if row is None:
        raise ProblemError("scenario-running", "Wait for the running scenario to end, or stop it.")
    return _run_out(row)


async def _require_dormant(conn: Conn, now: datetime) -> None:
    seen = await repository.last_seen(conn, DORMANT.method, DORMANT.path)
    if seen is None or now - seen < STILL_QUIET:
        raise ProblemError(
            "scenario-unavailable", "The route was used recently. It is quiet again after the next reset."
        )


async def list_runs(ctx: AppContext, principal: Principal, paging: PageRequest) -> Page[ScenarioRun]:
    require_demo(ctx, principal)
    async with ctx.db.begin() as conn:
        total, rows = await repository.list_runs(conn, paging.page_size, paging.offset)
    items = [_run_out(row) for row in rows]
    return Page(page=paging.page, page_size=paging.page_size, total=total, items=items)


async def cancel(ctx: AppContext, principal: Principal, run_id: UUID) -> None:
    require_demo(ctx, principal)
    async with ctx.db.begin() as conn:
        if await repository.get_run(conn, run_id) is None:
            raise not_found("The run")
        await repository.finish(conn, run_id, "CANCELLED")
