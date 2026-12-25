"""Queries behind the detection endpoints."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from app.core.db import Conn, Row, execute, fetch_all, fetch_one, fetch_value, lock

DETECTION = """
SELECT d.*, s.name AS service_name, e.method AS endpoint_method, e.route AS endpoint_route,
       u.display_name AS triaged_by_name
FROM detection d JOIN service s ON s.id = d.service_id
LEFT JOIN endpoint e ON e.id = d.endpoint_id
LEFT JOIN app_user u ON u.id = d.triaged_by
"""


async def list_detections(
    conn: Conn, tenant_id: UUID, filters: dict[str, Any], limit: int, offset: int
) -> tuple[int, Sequence[Row]]:
    """`filters` maps the names below to values; missing or None means no restriction."""
    conditions = {
        "service_id": "d.service_id = :service_id",
        "types": "d.type = ANY(:types)",
        "severities": "d.severity = ANY(:severities)",
        "statuses": "d.status = ANY(:statuses)",
        "endpoint_id": "d.endpoint_id = :endpoint_id",
        "incident_id": "d.incident_id = :incident_id",
        "since": "d.detected_at >= :since",
        "until": "d.detected_at < :until",
    }
    active = {name: value for name, value in filters.items() if value is not None}
    where = " AND ".join(["d.tenant_id = :tenant_id", *(conditions[name] for name in active)])
    total = await fetch_value(
        conn, f"SELECT count(*) FROM detection d WHERE {where}", tenant_id=tenant_id, **active
    )
    rows = await fetch_all(
        conn,
        f"{DETECTION} WHERE {where} ORDER BY d.detected_at DESC, d.id LIMIT :limit OFFSET :offset",
        tenant_id=tenant_id,
        limit=limit,
        offset=offset,
        **active,
    )
    return int(total), rows


async def detections_by_id(conn: Conn, ids: Sequence[UUID]) -> Sequence[Row]:
    return await fetch_all(
        conn, f"{DETECTION} WHERE d.id = ANY(:ids) ORDER BY d.detected_at, d.id", ids=list(ids)
    )


async def get_detection(conn: Conn, tenant_id: UUID, detection_id: UUID) -> Row | None:
    return await fetch_one(
        conn,
        f"{DETECTION} WHERE d.id = :id AND d.tenant_id = :tenant_id",
        id=detection_id,
        tenant_id=tenant_id,
    )


async def evidence(conn: Conn, detection_id: UUID) -> Sequence[Row]:
    return await fetch_all(
        conn, "SELECT * FROM detection_evidence WHERE detection_id = :id ORDER BY window_end", id=detection_id
    )


async def lock_service(conn: Conn, service_id: UUID) -> None:
    """Triage and evaluation change the same rows, so they run one after the other."""
    await lock(conn, f"detect:{service_id}")


async def set_status(
    conn: Conn,
    detection_id: UUID,
    status: str,
    note: str | None,
    user_id: UUID,
    now: datetime,
    *,
    keep_note: bool,
) -> None:
    await execute(
        conn,
        """UPDATE detection SET status = :status,
             resolution_reason = CASE WHEN :status = 'RESOLVED' THEN 'USER' END,
             triaged_by = :user_id, triaged_at = :now, updated_at = :now,
             triage_note = CASE WHEN :keep_note THEN triage_note ELSE :note END
           WHERE id = :id""",
        id=detection_id,
        status=status,
        note=note,
        user_id=user_id,
        now=now,
        keep_note=keep_note,
    )


async def set_note(conn: Conn, detection_id: UUID, note: str | None, now: datetime) -> None:
    await execute(
        conn,
        "UPDATE detection SET triage_note = :note, updated_at = :now WHERE id = :id",
        id=detection_id,
        note=note,
        now=now,
    )


async def detector_facts(conn: Conn, service_id: UUID, oldest: datetime) -> Row:
    """What decides whether each detector has the data it needs."""
    row = await fetch_one(
        conn,
        """
        SELECT s.learning_completed_at, s.first_event_at,
          EXISTS (SELECT 1 FROM client_minute c WHERE c.service_id = s.id AND c.distinct_owners > 0)
            AS has_owners,
          EXISTS (SELECT 1 FROM model_artifact m WHERE m.service_id = s.id) AS has_model,
          EXISTS (SELECT 1 FROM endpoint e WHERE e.service_id = s.id AND e.auth_expectation <> 'UNKNOWN')
            AS has_expectations,
          ARRAY(SELECT DISTINCT b.subject_kind || ':' || b.metric FROM baseline b
                WHERE b.service_id = s.id AND b.computed_at > :oldest AND (
                     (b.scope = 'HOUR_OF_WEEK' AND b.sample_count >= 12)
                  OR (b.scope = 'HOUR_OF_DAY' AND b.sample_count >= 36)
                  OR (b.scope = 'ALL' AND b.sample_count >= 72))) AS baselines
        FROM service s WHERE s.id = :service_id
        """,
        service_id=service_id,
        oldest=oldest,
    )
    assert row is not None
    return row
