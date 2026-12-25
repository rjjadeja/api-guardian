from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path, Query

from app.auth.dependencies import Analyst, CurrentUser
from app.context import Context
from app.core.pagination import Page, Paging
from app.core.schemas import HttpMethod, SafeText
from app.inventory import service
from app.inventory.schemas import EndpointFlag, EndpointOut, EndpointSort, EndpointUpdate

router = APIRouter(tags=["endpoints"])
EndpointIdPath = Annotated[int, Path(ge=1, le=2**31 - 1)]


@router.get("/services/{service_id}/endpoints", operation_id="listEndpoints")
async def list_endpoints(
    ctx: Context,
    principal: CurrentUser,
    service_id: UUID,
    paging: Paging,
    q: Annotated[SafeText | None, Query(max_length=200)] = None,
    method: HttpMethod | None = None,
    flag: EndpointFlag | None = None,
    sort: EndpointSort = "route",
) -> Page[EndpointOut]:
    return await service.list_endpoints(
        ctx, principal, service_id, paging, q=q, method=method, flag=flag, sort=sort
    )


@router.get("/endpoints/{endpoint_id}", operation_id="getEndpoint")
async def get_endpoint(ctx: Context, principal: CurrentUser, endpoint_id: EndpointIdPath) -> EndpointOut:
    return await service.get_endpoint(ctx, principal, endpoint_id)


@router.patch("/endpoints/{endpoint_id}", operation_id="updateEndpoint")
async def update_endpoint(
    ctx: Context, principal: Analyst, endpoint_id: EndpointIdPath, body: EndpointUpdate
) -> EndpointOut:
    return await service.update_endpoint(ctx, principal, endpoint_id, body)
