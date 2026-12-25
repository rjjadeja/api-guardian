from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from app.core.db import Conn, Row, execute, fetch_all, fetch_one, fetch_value

SERVICE = """
SELECT s.*, i.id AS active_incident_id, i.severity AS incident_severity,
       (SELECT count(*)::int FROM detection d WHERE d.service_id = s.id AND d.status = 'OPEN')
         AS open_detections
FROM service s LEFT JOIN incident i ON i.service_id = s.id AND i.state = 'ACTIVE'
"""
KEY_COLUMNS = "id, name, display_prefix, created_at, last_used_at, revoked_at"


async def count_services(conn: Conn, tenant_id: UUID) -> int:
    return int(await fetch_value(conn, "SELECT count(*) FROM service WHERE tenant_id = :id", id=tenant_id))


async def list_services(conn: Conn, tenant_id: UUID, limit: int, offset: int) -> Sequence[Row]:
    return await fetch_all(
        conn,
        SERVICE + "WHERE s.tenant_id = :tenant_id ORDER BY s.name, s.id LIMIT :limit OFFSET :offset",
        tenant_id=tenant_id,
        limit=limit,
        offset=offset,
    )


async def get_service(conn: Conn, tenant_id: UUID, service_id: UUID) -> Row | None:
    return await fetch_one(
        conn,
        SERVICE + "WHERE s.id = :service_id AND s.tenant_id = :tenant_id",
        service_id=service_id,
        tenant_id=tenant_id,
    )


async def owns_endpoint(conn: Conn, service_id: UUID, endpoint_id: int) -> bool:
    return bool(
        await fetch_value(
            conn,
            "SELECT EXISTS (SELECT 1 FROM endpoint WHERE id = :id AND service_id = :service_id)",
            id=endpoint_id,
            service_id=service_id,
        )
    )


async def insert_service(
    conn: Conn, tenant_id: UUID, name: str, environment: str, public_ref: str
) -> UUID | None:
    """Return None when the name is already used in the tenant."""
    value = await fetch_value(
        conn,
        """INSERT INTO service (tenant_id, name, environment, public_ref)
           VALUES (:tenant_id, :name, :environment, :public_ref)
           ON CONFLICT (tenant_id, name) DO NOTHING RETURNING id""",
        tenant_id=tenant_id,
        name=name,
        environment=environment,
        public_ref=public_ref,
    )
    return UUID(str(value)) if value else None


async def name_taken(conn: Conn, tenant_id: UUID, name: str, except_id: UUID) -> bool:
    return bool(
        await fetch_value(
            conn,
            """SELECT EXISTS (SELECT 1 FROM service
               WHERE tenant_id = :tenant_id AND name = :name AND id <> :except_id)""",
            tenant_id=tenant_id,
            name=name,
            except_id=except_id,
        )
    )


async def update_service(conn: Conn, service_id: UUID, name: str, environment: str) -> None:
    await execute(
        conn,
        "UPDATE service SET name = :name, environment = :environment WHERE id = :id",
        id=service_id,
        name=name,
        environment=environment,
    )


async def delete_service(conn: Conn, tenant_id: UUID, service_id: UUID) -> bool:
    return (
        await execute(
            conn,
            "DELETE FROM service WHERE id = :id AND tenant_id = :tenant_id",
            id=service_id,
            tenant_id=tenant_id,
        )
        > 0
    )


async def count_keys(conn: Conn, service_id: UUID) -> int:
    return int(
        await fetch_value(conn, "SELECT count(*) FROM ingest_key WHERE service_id = :id", id=service_id)
    )


async def list_keys(conn: Conn, service_id: UUID, limit: int, offset: int) -> Sequence[Row]:
    return await fetch_all(
        conn,
        f"""SELECT {KEY_COLUMNS} FROM ingest_key WHERE service_id = :service_id
            ORDER BY created_at DESC, id LIMIT :limit OFFSET :offset""",
        service_id=service_id,
        limit=limit,
        offset=offset,
    )


async def insert_key(
    conn: Conn, service_id: UUID, name: str, key_hash: bytes, prefix: str, created_by: UUID | None
) -> Row:
    row = await fetch_one(
        conn,
        f"""INSERT INTO ingest_key (service_id, name, key_hash, display_prefix, created_by)
            VALUES (:service_id, :name, :key_hash, :prefix, :created_by)
            RETURNING {KEY_COLUMNS}""",
        service_id=service_id,
        name=name,
        key_hash=key_hash,
        prefix=prefix,
        created_by=created_by,
    )
    assert row is not None
    return row


async def revoke_key(conn: Conn, service_id: UUID, key_id: UUID, now: datetime) -> bool:
    return (
        await execute(
            conn,
            """UPDATE ingest_key SET revoked_at = coalesce(revoked_at, :now)
               WHERE id = :id AND service_id = :service_id""",
            now=now,
            id=key_id,
            service_id=service_id,
        )
        > 0
    )
