from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import AwareDatetime

from app.auth.dependencies import CurrentUser
from app.context import Context
from app.metrics import service
from app.metrics.schemas import MetricSeries, ServiceHealth

router = APIRouter(prefix="/services/{service_id}", tags=["metrics"])


@router.get("/health", operation_id="getServiceHealth")
async def health(ctx: Context, principal: CurrentUser, service_id: UUID) -> ServiceHealth:
    return await service.service_health(ctx, principal, service_id)


@router.get("/metrics", operation_id="getServiceMetrics")
async def metrics(
    ctx: Context,
    principal: CurrentUser,
    service_id: UUID,
    endpoint: Annotated[int | None, Query(ge=1, le=2**31 - 1)] = None,
    from_: Annotated[AwareDatetime | None, Query(alias="from")] = None,
    to: Annotated[AwareDatetime | None, Query()] = None,
    step: Annotated[Literal["60", "300", "900", "3600"] | None, Query()] = None,
) -> MetricSeries:
    seconds = int(step) if step else None
    return await service.metric_series(ctx, principal, service_id, endpoint, from_, to, seconds)
