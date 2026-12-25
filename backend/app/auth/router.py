from __future__ import annotations

from fastapi import APIRouter

from app.auth import service
from app.auth.dependencies import ClientAddress, CurrentUser
from app.auth.schemas import AuthSession, LoginRequest, Me, RefreshRequest, SignupRequest
from app.context import Context

router = APIRouter(tags=["auth"])


@router.post("/auth/signup", status_code=201, operation_id="signup")
async def signup(ctx: Context, address: ClientAddress, body: SignupRequest) -> AuthSession:
    await service.limit_attempts(ctx, "signup", address)
    return await service.signup(ctx, body)


@router.post("/auth/login", operation_id="login")
async def login(ctx: Context, address: ClientAddress, body: LoginRequest) -> AuthSession:
    await service.limit_attempts(ctx, "login", address)
    return await service.login(ctx, body)


@router.post("/auth/refresh", operation_id="refreshSession")
async def refresh(ctx: Context, body: RefreshRequest) -> AuthSession:
    return await service.refresh(ctx, body.refresh_token)


@router.post("/auth/logout", status_code=204, operation_id="logout")
async def logout(ctx: Context, body: RefreshRequest) -> None:
    await service.logout(ctx, body.refresh_token)


@router.get("/me", operation_id="getMe")
async def me(ctx: Context, principal: CurrentUser) -> Me:
    return await service.me(ctx, principal.user_id)
