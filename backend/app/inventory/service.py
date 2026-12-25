from __future__ import annotations

from uuid import UUID

from app.auth.dependencies import Principal
from app.context import AppContext
from app.core.db import Row
from app.core.pagination import Page, PageRequest
from app.core.problems import not_found
from app.detection.defaults import THRESHOLDS
from app.detection.histogram import quantile
from app.detection.types import DetectionType
from app.inventory import repository
from app.inventory.schemas import EndpointFlag, EndpointOut, EndpointSort, EndpointUpdate
from app.services.service import require_service

QUIET_DAYS = THRESHOLDS[DetectionType.QUIET_ENDPOINT].default


def _endpoint(row: Row) -> EndpointOut:
    requests = row["requests_24h"]
    return EndpointOut.model_validate(
        {
            **row,
            "error_ratio_24h": row["errors"] / requests if requests else None,
            "p95_ms_24h": quantile(row["latency_hist"], 0.95, row["latency_max"]) if requests else None,
        }
    )


async def list_endpoints(
    ctx: AppContext,
    principal: Principal,
    service_id: UUID,
    paging: PageRequest,
    *,
    q: str | None,
    method: str | None,
    flag: EndpointFlag | None,
    sort: EndpointSort,
) -> Page[EndpointOut]:
    async with ctx.db.begin() as conn:
        await require_service(conn, principal.tenant_id, service_id)
        total, rows = await repository.list_endpoints(
            conn,
            service_id,
            ctx.clock.now(),
            QUIET_DAYS,
            q=q,
            method=method,
            flag=flag,
            sort=sort,
            limit=paging.page_size,
            offset=paging.offset,
        )
    items = [_endpoint(row) for row in rows]
    return Page(page=paging.page, page_size=paging.page_size, total=total, items=items)


async def get_endpoint(ctx: AppContext, principal: Principal, endpoint_id: int) -> EndpointOut:
    async with ctx.db.begin() as conn:
        row = await repository.get_endpoint(
            conn, principal.tenant_id, endpoint_id, ctx.clock.now(), QUIET_DAYS
        )
    if row is None:
        raise not_found("The endpoint")
    return _endpoint(row)


async def update_endpoint(
    ctx: AppContext, principal: Principal, endpoint_id: int, request: EndpointUpdate
) -> EndpointOut:
    now = ctx.clock.now()
    async with ctx.db.begin() as conn:
        if await repository.get_endpoint(conn, principal.tenant_id, endpoint_id, now, QUIET_DAYS) is None:
            raise not_found("The endpoint")
        await repository.update_flags(conn, endpoint_id, request.model_dump(exclude_unset=True))
        row = await repository.get_endpoint(conn, principal.tenant_id, endpoint_id, now, QUIET_DAYS)
    assert row is not None
    return _endpoint(row)
