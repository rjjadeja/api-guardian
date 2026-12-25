from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from app.core.db import Conn, Row, fetch_all, fetch_one, fetch_value
from app.detection.repository import DETECTION

INCIDENT = """
SELECT i.*, s.name AS service_name, e.method AS endpoint_method, e.route AS endpoint_route,
       (SELECT count(*)::int FROM detection d WHERE d.incident_id = i.id) AS detection_count,
       EXISTS (SELECT 1 FROM ai_report r WHERE r.incident_id = i.id) AS has_report
FROM incident i JOIN service s ON s.id = i.service_id
LEFT JOIN endpoint e ON e.id = i.first_degraded_endpoint_id
"""
DETECTIONS_SHOWN = 100


async def list_incidents(
    conn: Conn, tenant_id: UUID, filters: dict[str, Any], limit: int, offset: int
) -> tuple[int, Sequence[Row]]:
    conditions = {
        "service_id": "i.service_id = :service_id",
        "states": "i.state = ANY(:states)",
        "severities": "i.severity = ANY(:severities)",
        "since": "i.started_at >= :since",
        "until": "i.started_at < :until",
    }
    active = {name: value for name, value in filters.items() if value is not None}
    where = " AND ".join(["i.tenant_id = :tenant_id", *(conditions[name] for name in active)])
    total = await fetch_value(
        conn, f"SELECT count(*) FROM incident i WHERE {where}", tenant_id=tenant_id, **active
    )
    rows = await fetch_all(
        conn,
        f"{INCIDENT} WHERE {where} ORDER BY i.started_at DESC, i.number DESC LIMIT :limit OFFSET :offset",
        tenant_id=tenant_id,
        limit=limit,
        offset=offset,
        **active,
    )
    return int(total), rows


async def incidents_by_id(conn: Conn, ids: Sequence[UUID]) -> Sequence[Row]:
    return await fetch_all(conn, f"{INCIDENT} WHERE i.id = ANY(:ids) ORDER BY i.number", ids=list(ids))


async def get_incident(conn: Conn, tenant_id: UUID, incident_id: UUID) -> Row | None:
    return await fetch_one(
        conn, f"{INCIDENT} WHERE i.id = :id AND i.tenant_id = :tenant_id", id=incident_id, tenant_id=tenant_id
    )


async def lock_incident(conn: Conn, incident_id: UUID) -> Row | None:
    return await fetch_one(conn, "SELECT * FROM incident WHERE id = :id FOR UPDATE", id=incident_id)


async def incident_detections(conn: Conn, incident_id: UUID) -> Sequence[Row]:
    return await fetch_all(
        conn,
        f"{DETECTION} WHERE d.incident_id = :id ORDER BY d.onset_at, d.id LIMIT {DETECTIONS_SHOWN}",
        id=incident_id,
    )


async def endpoint_labels(conn: Conn, service_id: UUID) -> dict[int, str]:
    rows = await fetch_all(
        conn, "SELECT id, method, route FROM endpoint WHERE service_id = :id", id=service_id
    )
    return {row["id"]: f"{row['method']} {row['route']}" for row in rows}
