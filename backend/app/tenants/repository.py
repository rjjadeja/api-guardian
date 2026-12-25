from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from app.auth.repository import USER_COLUMNS
from app.core.db import Conn, Row, execute, fetch_all, fetch_one, fetch_value


async def rename_tenant(conn: Conn, tenant_id: UUID, name: str) -> Row | None:
    return await fetch_one(
        conn, "UPDATE tenant SET name = :name WHERE id = :id RETURNING *", name=name, id=tenant_id
    )


async def count_users(conn: Conn, tenant_id: UUID) -> int:
    return int(await fetch_value(conn, "SELECT count(*) FROM app_user WHERE tenant_id = :id", id=tenant_id))


async def list_users(conn: Conn, tenant_id: UUID, limit: int, offset: int) -> Sequence[Row]:
    return await fetch_all(
        conn,
        f"""SELECT {USER_COLUMNS} FROM app_user WHERE tenant_id = :tenant_id
            ORDER BY created_at, id LIMIT :limit OFFSET :offset""",
        tenant_id=tenant_id,
        limit=limit,
        offset=offset,
    )


async def lock_admins(conn: Conn, tenant_id: UUID) -> set[UUID]:
    """Active administrators, locked so that two of them cannot demote each other at once."""
    rows = await fetch_all(
        conn,
        """SELECT id FROM app_user WHERE tenant_id = :tenant_id AND role = 'ADMIN' AND is_active
           ORDER BY id FOR UPDATE""",
        tenant_id=tenant_id,
    )
    return {row["id"] for row in rows}


async def get_user(conn: Conn, tenant_id: UUID, user_id: UUID) -> Row | None:
    return await fetch_one(
        conn,
        f"SELECT {USER_COLUMNS} FROM app_user WHERE id = :id AND tenant_id = :tenant_id",
        id=user_id,
        tenant_id=tenant_id,
    )


async def update_user(conn: Conn, user_id: UUID, display_name: str, role: str, is_active: bool) -> Row:
    row = await fetch_one(
        conn,
        f"""UPDATE app_user SET display_name = :display_name, role = :role, is_active = :is_active
            WHERE id = :id RETURNING {USER_COLUMNS}""",
        id=user_id,
        display_name=display_name,
        role=role,
        is_active=is_active,
    )
    assert row is not None
    return row


async def delete_user(conn: Conn, user_id: UUID) -> None:
    await execute(conn, "DELETE FROM app_user WHERE id = :id", id=user_id)
