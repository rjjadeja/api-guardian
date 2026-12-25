from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from app.auth.dependencies import Admin, CurrentUser
from app.context import Context
from app.core.pagination import Page, Paging
from app.services import service
from app.services.schemas import (
    IngestKeyCreate,
    IngestKeyCreated,
    IngestKeyOut,
    ServiceCreate,
    ServiceOut,
    ServiceUpdate,
)

router = APIRouter(prefix="/services", tags=["services"])


@router.get("", operation_id="listServices")
async def list_services(ctx: Context, principal: CurrentUser, paging: Paging) -> Page[ServiceOut]:
    return await service.list_services(ctx, principal, paging)


@router.post("", status_code=201, operation_id="createService")
async def create_service(ctx: Context, principal: Admin, body: ServiceCreate) -> ServiceOut:
    return await service.create_service(ctx, principal, body)


@router.get("/{service_id}", operation_id="getService")
async def get_service(ctx: Context, principal: CurrentUser, service_id: UUID) -> ServiceOut:
    return await service.get_service(ctx, principal, service_id)


@router.patch("/{service_id}", operation_id="updateService")
async def update_service(ctx: Context, principal: Admin, service_id: UUID, body: ServiceUpdate) -> ServiceOut:
    return await service.update_service(ctx, principal, service_id, body)


@router.delete("/{service_id}", status_code=204, operation_id="deleteService")
async def delete_service(ctx: Context, principal: Admin, service_id: UUID) -> None:
    await service.delete_service(ctx, principal, service_id)


@router.get("/{service_id}/keys", operation_id="listIngestKeys")
async def list_keys(
    ctx: Context, principal: CurrentUser, service_id: UUID, paging: Paging
) -> Page[IngestKeyOut]:
    return await service.list_keys(ctx, principal, service_id, paging)


@router.post("/{service_id}/keys", status_code=201, operation_id="createIngestKey")
async def create_key(
    ctx: Context, principal: Admin, service_id: UUID, body: IngestKeyCreate
) -> IngestKeyCreated:
    return await service.create_key(ctx, principal, service_id, body)


@router.delete("/{service_id}/keys/{key_id}", status_code=204, operation_id="revokeIngestKey")
async def revoke_key(ctx: Context, principal: Admin, service_id: UUID, key_id: UUID) -> None:
    await service.revoke_key(ctx, principal, service_id, key_id)
