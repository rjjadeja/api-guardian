from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from app.auth.dependencies import Admin
from app.auth.schemas import TenantOut, UserOut
from app.context import Context
from app.core.pagination import Page, Paging
from app.tenants import service
from app.tenants.schemas import TenantUpdate, UserCreate, UserUpdate

router = APIRouter(tags=["tenant"])


@router.patch("/tenant", operation_id="updateTenant")
async def update_tenant(ctx: Context, principal: Admin, body: TenantUpdate) -> TenantOut:
    return await service.rename(ctx, principal, body)


@router.get("/users", operation_id="listUsers")
async def list_users(ctx: Context, principal: Admin, paging: Paging) -> Page[UserOut]:
    return await service.list_users(ctx, principal, paging)


@router.post("/users", status_code=201, operation_id="createUser")
async def create_user(ctx: Context, principal: Admin, body: UserCreate) -> UserOut:
    return await service.create_user(ctx, principal, body)


@router.patch("/users/{user_id}", operation_id="updateUser")
async def update_user(ctx: Context, principal: Admin, user_id: UUID, body: UserUpdate) -> UserOut:
    return await service.update_user(ctx, principal, user_id, body)


@router.delete("/users/{user_id}", status_code=204, operation_id="deleteUser")
async def delete_user(ctx: Context, principal: Admin, user_id: UUID) -> None:
    await service.delete_user(ctx, principal, user_id)
