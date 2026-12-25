from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.auth.dependencies import Principal
from app.context import AppContext
from app.core.db import Conn, Row
from app.core.pagination import Page, PageRequest
from app.core.problems import ProblemError, not_found
from app.core.redis import REDIS_ERRORS, stream_key
from app.core.security import display_prefix, new_ingest_key, new_public_ref, sha256
from app.metrics.service import health_summaries, learning_of
from app.services import repository
from app.services.schemas import (
    IngestKeyCreate,
    IngestKeyCreated,
    IngestKeyOut,
    ServiceCreate,
    ServiceOut,
    ServiceUpdate,
)

NAME_TAKEN = "A service with this name already exists."


async def _present(ctx: AppContext, conn: Conn, rows: Sequence[Row]) -> list[ServiceOut]:
    health = await health_summaries(ctx, conn, rows) if rows else {}
    return [
        ServiceOut.model_validate(
            {**row, "learning": await learning_of(ctx, conn, row), "health": health[row["id"]]}
        )
        for row in rows
    ]


async def require_service(conn: Conn, tenant_id: UUID, service_id: UUID) -> Row:
    row = await repository.get_service(conn, tenant_id, service_id)
    if row is None:
        raise not_found("The service")
    return row


async def list_services(ctx: AppContext, principal: Principal, paging: PageRequest) -> Page[ServiceOut]:
    async with ctx.db.begin() as conn:
        total = await repository.count_services(conn, principal.tenant_id)
        rows = await repository.list_services(conn, principal.tenant_id, paging.page_size, paging.offset)
        items = await _present(ctx, conn, rows)
    return Page(page=paging.page, page_size=paging.page_size, total=total, items=items)


async def get_service(ctx: AppContext, principal: Principal, service_id: UUID) -> ServiceOut:
    async with ctx.db.begin() as conn:
        row = await require_service(conn, principal.tenant_id, service_id)
        return (await _present(ctx, conn, [row]))[0]


async def create_service(ctx: AppContext, principal: Principal, request: ServiceCreate) -> ServiceOut:
    async with ctx.db.begin() as conn:
        service_id = await repository.insert_service(
            conn, principal.tenant_id, request.name, request.environment, new_public_ref()
        )
        if service_id is None:
            raise ProblemError("conflict", NAME_TAKEN)
        row = await require_service(conn, principal.tenant_id, service_id)
        return (await _present(ctx, conn, [row]))[0]


async def update_service(
    ctx: AppContext, principal: Principal, service_id: UUID, request: ServiceUpdate
) -> ServiceOut:
    async with ctx.db.begin() as conn:
        row = await require_service(conn, principal.tenant_id, service_id)
        name = request.name or row["name"]
        if await repository.name_taken(conn, principal.tenant_id, name, service_id):
            raise ProblemError("conflict", NAME_TAKEN)
        try:
            await repository.update_service(conn, service_id, name, request.environment or row["environment"])
        except IntegrityError as error:
            raise ProblemError("conflict", NAME_TAKEN) from error
        row = await require_service(conn, principal.tenant_id, service_id)
        return (await _present(ctx, conn, [row]))[0]


async def delete_service(ctx: AppContext, principal: Principal, service_id: UUID) -> None:
    async with ctx.db.begin() as conn:
        if not await repository.delete_service(conn, principal.tenant_id, service_id):
            raise not_found("The service")
    ctx.ingest_keys.clear()
    try:
        await ctx.redis.delete(stream_key(str(service_id)))
    except REDIS_ERRORS:
        return  # the stream expires on its own


async def list_keys(
    ctx: AppContext, principal: Principal, service_id: UUID, paging: PageRequest
) -> Page[IngestKeyOut]:
    async with ctx.db.begin() as conn:
        await require_service(conn, principal.tenant_id, service_id)
        total = await repository.count_keys(conn, service_id)
        rows = await repository.list_keys(conn, service_id, paging.page_size, paging.offset)
    items = [IngestKeyOut.model_validate(dict(row)) for row in rows]
    return Page(page=paging.page, page_size=paging.page_size, total=total, items=items)


async def create_key(
    ctx: AppContext, principal: Principal, service_id: UUID, request: IngestKeyCreate
) -> IngestKeyCreated:
    async with ctx.db.begin() as conn:
        service = await require_service(conn, principal.tenant_id, service_id)
        key = new_ingest_key(service["public_ref"])
        row = await repository.insert_key(
            conn, service_id, request.name, sha256(key), display_prefix(key), principal.user_id
        )
    return IngestKeyCreated.model_validate({**row, "key": key})


async def revoke_key(ctx: AppContext, principal: Principal, service_id: UUID, key_id: UUID) -> None:
    async with ctx.db.begin() as conn:
        await require_service(conn, principal.tenant_id, service_id)
        if not await repository.revoke_key(conn, service_id, key_id, ctx.clock.now()):
            raise not_found("The key")
    ctx.ingest_keys.clear()
