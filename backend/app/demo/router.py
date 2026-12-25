from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from app.auth.dependencies import Analyst, CurrentUser
from app.context import Context
from app.core.pagination import Page, Paging
from app.demo import service
from app.demo.schemas import ScenarioList, ScenarioRun, ScenarioRunRequest

router = APIRouter(prefix="/simulator", tags=["simulator"])


@router.get("/scenarios", operation_id="listScenarios")
async def list_scenarios(ctx: Context, principal: CurrentUser) -> ScenarioList:
    return service.list_scenarios(ctx, principal)


@router.post("/scenarios/{name}/run", status_code=202, operation_id="runScenario")
async def run_scenario(
    ctx: Context, principal: Analyst, name: str, body: ScenarioRunRequest | None = None
) -> ScenarioRun:
    return await service.start(ctx, principal, name, body.seed if body else None)


@router.get("/runs", operation_id="listScenarioRuns")
async def list_runs(ctx: Context, principal: CurrentUser, paging: Paging) -> Page[ScenarioRun]:
    return await service.list_runs(ctx, principal, paging)


@router.delete("/runs/{run_id}", status_code=204, operation_id="cancelScenarioRun")
async def cancel_run(ctx: Context, principal: Analyst, run_id: UUID) -> None:
    await service.cancel(ctx, principal, run_id)
