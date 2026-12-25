from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, SecretStr

from app.core.schemas import Email, Input, Name, NewPassword, Role, SafeText


class SignupRequest(Input):
    tenant_name: Name
    display_name: Name
    email: Email
    password: NewPassword


class LoginRequest(Input):
    email: Email
    password: Annotated[SecretStr, Field(min_length=1, max_length=128)]


class RefreshRequest(Input):
    refresh_token: Annotated[SafeText, Field(min_length=20, max_length=200)]


class UserOut(BaseModel):
    id: UUID
    email: str
    display_name: str
    role: Role
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None


class TenantOut(BaseModel):
    id: UUID
    name: str
    is_demo: bool
    created_at: datetime


class Me(BaseModel):
    user: UserOut
    tenant: TenantOut


class AuthSession(Me):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"  # noqa: S105
    expires_in: int
    refresh_token: str
