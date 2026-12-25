"""Authentication and permission checks for routers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, Request

from app.auth import repository
from app.context import AppContext, Context
from app.core.problems import ProblemError
from app.core.redis import DEMO_ACTIVE_KEY, REDIS_ERRORS
from app.core.schemas import Role
from app.core.security import AccessClaims, InvalidTokenError, decode_access_token

DEMO_ACTIVE_SECONDS = 600


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    tenant_id: UUID
    role: Role
    is_demo: bool
    token_expires_at: datetime


def client_address(request: Request, ctx: Context) -> str:
    """Address used for limits. Behind a proxy it comes from the header that this proxy controls."""
    header = ctx.settings.client_ip_header
    if header and (value := request.headers.get(header)):
        return value.strip()[:64]
    return request.client.host if request.client else "unknown"


async def current_principal(
    ctx: Context, authorization: Annotated[str | None, Header(include_in_schema=False)] = None
) -> Principal:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ProblemError("invalid-token", "A bearer token is required.")
    try:
        claims = decode_access_token(ctx.settings.jwt_secret.get_secret_value(), token, ctx.clock.now())
    except InvalidTokenError:
        raise ProblemError("invalid-token", "The access token is invalid or has expired.") from None
    principal = await _load(ctx, claims)
    if principal is None:
        raise ProblemError("invalid-token", "The account is not active.")
    if principal.is_demo:
        await _note_demo_use(ctx)
    return principal


async def _load(ctx: AppContext, claims: AccessClaims) -> Principal | None:
    cached: Principal | None = ctx.users.get(claims.user_id)
    if cached is not None:
        return replace(cached, token_expires_at=claims.expires_at)
    async with ctx.db.begin() as conn:
        row = await repository.user_with_tenant(conn, claims.user_id)
    if row is None or not row["is_active"]:
        return None
    principal = Principal(row["id"], row["tenant_id"], Role(row["role"]), row["is_demo"], claims.expires_at)
    ctx.users.put(claims.user_id, principal)
    return principal


async def _note_demo_use(ctx: AppContext) -> None:
    """The demo traffic is generated only while somebody looks at it."""
    if ctx.demo_noted.get("noted"):
        return
    ctx.demo_noted.put("noted", True)
    try:
        await ctx.redis.set(DEMO_ACTIVE_KEY, "1", ex=DEMO_ACTIVE_SECONDS)
    except REDIS_ERRORS:
        ctx.demo_noted.clear()


CurrentUser = Annotated[Principal, Depends(current_principal)]


def require(*roles: Role) -> Callable[[Principal], Awaitable[Principal]]:
    async def check(principal: CurrentUser) -> Principal:
        if principal.role not in roles:
            raise ProblemError("forbidden", "Your role does not allow this.")
        return principal

    return check


Admin = Annotated[Principal, Depends(require(Role.ADMIN))]
Analyst = Annotated[Principal, Depends(require(Role.ADMIN, Role.ANALYST))]
ClientAddress = Annotated[str, Depends(client_address)]
