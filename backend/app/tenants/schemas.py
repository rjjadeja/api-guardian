from __future__ import annotations

from app.core.schemas import Email, Input, Name, NewPassword, PartialInput, Role


class TenantUpdate(Input):
    name: Name


class UserCreate(Input):
    email: Email
    display_name: Name
    role: Role
    password: NewPassword


class UserUpdate(PartialInput):
    display_name: Name | None = None
    role: Role | None = None
    is_active: bool | None = None
