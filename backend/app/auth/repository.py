from __future__ import annotations

from datetime import datetime
from uuid import UUID

from app.core.db import Conn, Row, execute, fetch_one

USER_COLUMNS = "id, tenant_id, email, display_name, role, is_active, created_at, last_login_at"


async def insert_tenant(conn: Conn, name: str) -> Row:
    row = await fetch_one(conn, "INSERT INTO tenant (name) VALUES (:name) RETURNING *", name=name)
    assert row is not None
    return row


async def insert_user(
    conn: Conn, tenant_id: UUID, email: str, display_name: str, password_hash: str, role: str
) -> Row | None:
    """Return None when the address is already in use."""
    return await fetch_one(
        conn,
        f"""INSERT INTO app_user (tenant_id, email, display_name, password_hash, role)
            VALUES (:tenant_id, :email, :display_name, :password_hash, :role)
            ON CONFLICT (email) DO NOTHING RETURNING {USER_COLUMNS}""",
        tenant_id=tenant_id,
        email=email,
        display_name=display_name,
        password_hash=password_hash,
        role=role,
    )


async def user_by_email(conn: Conn, email: str) -> Row | None:
    return await fetch_one(conn, "SELECT * FROM app_user WHERE email = :email", email=email)


async def user_with_tenant(conn: Conn, user_id: UUID) -> Row | None:
    return await fetch_one(
        conn,
        """SELECT u.*, t.name AS tenant_name, t.is_demo, t.created_at AS tenant_created_at
           FROM app_user u JOIN tenant t ON t.id = u.tenant_id WHERE u.id = :user_id""",
        user_id=user_id,
    )


async def tenant_by_id(conn: Conn, tenant_id: UUID) -> Row | None:
    return await fetch_one(conn, "SELECT * FROM tenant WHERE id = :tenant_id", tenant_id=tenant_id)


async def set_last_login(conn: Conn, user_id: UUID, now: datetime) -> None:
    await execute(conn, "UPDATE app_user SET last_login_at = :now WHERE id = :id", now=now, id=user_id)


async def insert_refresh_token(
    conn: Conn, user_id: UUID, family_id: UUID, token_hash: bytes, now: datetime, expires_at: datetime
) -> None:
    await execute(
        conn,
        """INSERT INTO refresh_token (user_id, family_id, token_hash, created_at, expires_at)
           VALUES (:user_id, :family_id, :token_hash, :now, :expires_at)""",
        user_id=user_id,
        family_id=family_id,
        token_hash=token_hash,
        now=now,
        expires_at=expires_at,
    )


async def lock_refresh_token(conn: Conn, token_hash: bytes) -> Row | None:
    return await fetch_one(
        conn, "SELECT * FROM refresh_token WHERE token_hash = :hash FOR UPDATE", hash=token_hash
    )


async def mark_rotated(conn: Conn, token_id: UUID, now: datetime) -> None:
    await execute(
        conn,
        "UPDATE refresh_token SET rotated_at = coalesce(rotated_at, :now) WHERE id = :id",
        now=now,
        id=token_id,
    )


async def revoke_family(conn: Conn, family_id: UUID, now: datetime) -> None:
    await execute(
        conn,
        "UPDATE refresh_token SET revoked_at = :now WHERE family_id = :family AND revoked_at IS NULL",
        now=now,
        family=family_id,
    )


async def revoke_user_tokens(conn: Conn, user_id: UUID, now: datetime) -> None:
    await execute(
        conn,
        "UPDATE refresh_token SET revoked_at = :now WHERE user_id = :user_id AND revoked_at IS NULL",
        now=now,
        user_id=user_id,
    )
