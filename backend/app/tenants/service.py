from __future__ import annotations

from uuid import UUID

from app.auth.dependencies import Principal
from app.auth.repository import insert_user, revoke_user_tokens
from app.auth.schemas import TenantOut, UserOut
from app.context import AppContext
from app.core.pagination import Page, PageRequest
from app.core.problems import ProblemError, not_found
from app.core.schemas import Role
from app.tenants import repository
from app.tenants.schemas import TenantUpdate, UserCreate, UserUpdate


async def rename(ctx: AppContext, principal: Principal, request: TenantUpdate) -> TenantOut:
    async with ctx.db.begin() as conn:
        row = await repository.rename_tenant(conn, principal.tenant_id, request.name)
    if row is None:
        raise not_found("The workspace")
    return TenantOut.model_validate(dict(row))


async def list_users(ctx: AppContext, principal: Principal, paging: PageRequest) -> Page[UserOut]:
    async with ctx.db.begin() as conn:
        total = await repository.count_users(conn, principal.tenant_id)
        rows = await repository.list_users(conn, principal.tenant_id, paging.page_size, paging.offset)
    items = [UserOut.model_validate(dict(row)) for row in rows]
    return Page(page=paging.page, page_size=paging.page_size, total=total, items=items)


async def create_user(ctx: AppContext, principal: Principal, request: UserCreate) -> UserOut:
    password_hash = await ctx.passwords.hash(request.password.get_secret_value())
    async with ctx.db.begin() as conn:
        row = await insert_user(
            conn, principal.tenant_id, request.email, request.display_name, password_hash, request.role
        )
    if row is None:
        raise ProblemError("conflict", "An account with this address already exists.")
    return UserOut.model_validate(dict(row))


async def update_user(ctx: AppContext, principal: Principal, user_id: UUID, request: UserUpdate) -> UserOut:
    async with ctx.db.begin() as conn:
        admins = await repository.lock_admins(conn, principal.tenant_id)
        user = await repository.get_user(conn, principal.tenant_id, user_id)
        if user is None:
            raise not_found("The user")
        role = request.role or Role(user["role"])
        is_active = user["is_active"] if request.is_active is None else request.is_active
        if admins == {user_id} and (role is not Role.ADMIN or not is_active):
            raise ProblemError("last-admin", "The workspace needs at least one active administrator.")
        row = await repository.update_user(
            conn, user_id, request.display_name or user["display_name"], role, is_active
        )
        if not is_active:
            await revoke_user_tokens(conn, user_id, ctx.clock.now())
    ctx.users.clear()
    return UserOut.model_validate(dict(row))


async def delete_user(ctx: AppContext, principal: Principal, user_id: UUID) -> None:
    async with ctx.db.begin() as conn:
        admins = await repository.lock_admins(conn, principal.tenant_id)
        if await repository.get_user(conn, principal.tenant_id, user_id) is None:
            raise not_found("The user")
        if admins == {user_id}:
            raise ProblemError("last-admin", "The workspace needs at least one active administrator.")
        await repository.delete_user(conn, user_id)
    ctx.users.clear()
