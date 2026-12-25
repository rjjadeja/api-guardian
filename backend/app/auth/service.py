from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID, uuid4

from app.auth import repository
from app.auth.schemas import AuthSession, LoginRequest, Me, SignupRequest, TenantOut, UserOut
from app.context import AppContext
from app.core.db import Conn, Row
from app.core.problems import ProblemError
from app.core.schemas import Role
from app.core.security import (
    ACCESS_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
    create_access_token,
    new_refresh_token,
    sha256,
)

ATTEMPTS_PER_MINUTE = 10
REUSE_GRACE = timedelta(seconds=30)


async def limit_attempts(ctx: AppContext, action: str, address: str) -> None:
    allowance = await ctx.counter.hit(f"{action}:{address}", ATTEMPTS_PER_MINUTE)
    if not allowance.allowed:
        raise ProblemError(
            "rate-limited", "Too many attempts. Please wait a moment.", retry_after=allowance.retry_after
        )


async def signup(ctx: AppContext, request: SignupRequest) -> AuthSession:
    password_hash = await ctx.passwords.hash(request.password.get_secret_value())
    async with ctx.db.begin() as conn:
        tenant = await repository.insert_tenant(conn, request.tenant_name)
        user = await repository.insert_user(
            conn, tenant["id"], request.email, request.display_name, password_hash, Role.ADMIN
        )
        if user is None:
            raise ProblemError("conflict", "An account with this address already exists.")
        return await _start_session(ctx, conn, user, tenant)


async def login(ctx: AppContext, request: LoginRequest) -> AuthSession:
    async with ctx.db.begin() as conn:
        user = await repository.user_by_email(conn, request.email)
    stored = user["password_hash"] if user else None
    valid = await ctx.passwords.verify(stored, request.password.get_secret_value())
    if user is None or not valid or not user["is_active"]:
        raise ProblemError("invalid-credentials", "The address or the password is wrong.")
    async with ctx.db.begin() as conn:
        tenant = await repository.tenant_by_id(conn, user["tenant_id"])
        if tenant is None:
            raise ProblemError("invalid-credentials", "The address or the password is wrong.")
        return await _start_session(ctx, conn, user, tenant)


async def refresh(ctx: AppContext, token: str) -> AuthSession:
    now = ctx.clock.now()
    session: AuthSession | None = None
    async with ctx.db.begin() as conn:
        stored = await repository.lock_refresh_token(conn, sha256(token))
        if stored is not None and stored["revoked_at"] is None and stored["expires_at"] > now:
            rotated_at = stored["rotated_at"]
            if rotated_at is not None and now - rotated_at > REUSE_GRACE:
                await repository.revoke_family(conn, stored["family_id"], now)
            else:
                session = await _rotate(ctx, conn, stored, now)
    if session is None:
        raise ProblemError("invalid-token", "The session has ended. Please sign in again.")
    return session


async def _rotate(ctx: AppContext, conn: Conn, stored: Row, now: datetime) -> AuthSession | None:
    row = await repository.user_with_tenant(conn, stored["user_id"])
    if row is None or not row["is_active"]:
        return None
    await repository.mark_rotated(conn, stored["id"], now)
    return await _issue(ctx, conn, _user(row), _tenant_of(row), stored["family_id"], now)


async def logout(ctx: AppContext, token: str) -> None:
    async with ctx.db.begin() as conn:
        stored = await repository.lock_refresh_token(conn, sha256(token))
        if stored is not None:
            await repository.revoke_family(conn, stored["family_id"], ctx.clock.now())


async def me(ctx: AppContext, user_id: UUID) -> Me:
    async with ctx.db.begin() as conn:
        row = await repository.user_with_tenant(conn, user_id)
    if row is None:
        raise ProblemError("invalid-token", "The account no longer exists.")
    return Me(user=_user(row), tenant=_tenant_of(row))


async def _start_session(ctx: AppContext, conn: Conn, user: Row, tenant: Row) -> AuthSession:
    now = ctx.clock.now()
    await repository.set_last_login(conn, user["id"], now)
    out = _user(user).model_copy(update={"last_login_at": now})
    return await _issue(ctx, conn, out, TenantOut.model_validate(dict(tenant)), uuid4(), now)


async def _issue(
    ctx: AppContext, conn: Conn, user: UserOut, tenant: TenantOut, family_id: UUID, now: datetime
) -> AuthSession:
    refresh_token = new_refresh_token()
    await repository.insert_refresh_token(
        conn, user.id, family_id, sha256(refresh_token), now, now + REFRESH_TOKEN_TTL
    )
    secret = ctx.settings.jwt_secret.get_secret_value()
    return AuthSession(
        access_token=create_access_token(secret, user.id, tenant.id, user.role, now),
        expires_in=int(ACCESS_TOKEN_TTL.total_seconds()),
        refresh_token=refresh_token,
        user=user,
        tenant=tenant,
    )


def _user(row: Row) -> UserOut:
    return UserOut.model_validate(dict(row))


def _tenant_of(row: Row) -> TenantOut:
    return TenantOut(
        id=row["tenant_id"],
        name=row["tenant_name"],
        is_demo=row["is_demo"],
        created_at=row["tenant_created_at"],
    )
