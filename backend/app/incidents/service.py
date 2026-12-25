from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from app.ai import report as reports
from app.ai.client import ModelClient
from app.ai.schemas import ReportOut
from app.auth.dependencies import Principal
from app.context import AppContext
from app.core.db import Conn, Row
from app.core.pagination import Page, PageRequest
from app.core.problems import not_found
from app.core.schemas import EndpointRef
from app.detection.state_repository import (
    entry_from_json,
    incident_from_row,
    incident_members,
    update_incident,
)
from app.incidents import repository
from app.incidents.correlator import refresh, state_after_triage
from app.incidents.schemas import IncidentDetail, IncidentOut


def _presentable(row: Row) -> dict[str, Any]:
    endpoint = None
    if row["endpoint_method"]:
        endpoint = EndpointRef(
            endpoint_id=row["first_degraded_endpoint_id"],
            method=row["endpoint_method"],
            route=row["endpoint_route"],
        )
    return {**row, "first_degraded_endpoint": endpoint}


def incident_out(row: Row) -> IncidentOut:
    return IncidentOut.model_validate(_presentable(row))


async def _labels(conn: Conn, service_id: UUID) -> Callable[[int], str]:
    names = await repository.endpoint_labels(conn, service_id)
    return lambda endpoint_id: names.get(endpoint_id, f"endpoint {endpoint_id}")


async def list_incidents(
    ctx: AppContext, principal: Principal, filters: dict[str, Any], paging: PageRequest
) -> Page[IncidentOut]:
    async with ctx.db.begin() as conn:
        total, rows = await repository.list_incidents(
            conn, principal.tenant_id, filters, paging.page_size, paging.offset
        )
    items = [incident_out(row) for row in rows]
    return Page(page=paging.page, page_size=paging.page_size, total=total, items=items)


async def get_incident(ctx: AppContext, principal: Principal, incident_id: UUID) -> IncidentDetail:
    from app.detection.service import detection_out  # noqa: PLC0415 - triage there updates incidents here

    async with ctx.db.begin() as conn:
        row = await repository.get_incident(conn, principal.tenant_id, incident_id)
        if row is None:
            raise not_found("The incident")
        detections = await repository.incident_detections(conn, incident_id)
        label = await _labels(conn, row["service_id"])
        members = await incident_members(conn, incident_id)
        timeline = [entry_from_json(entry) for entry in row["timeline"]]
        evidence = reports.current_evidence(members, timeline, label)
        report = await reports.stored(conn, incident_id, evidence)
    return IncidentDetail.model_validate(
        {
            **_presentable(row),
            "detections": [detection_out(detection) for detection in detections],
            "report": report,
        }
    )


async def create_report(
    ctx: AppContext, client: ModelClient, principal: Principal, incident_id: UUID, *, regenerate: bool
) -> ReportOut:
    async with ctx.db.begin() as conn:
        row = await repository.get_incident(conn, principal.tenant_id, incident_id)
        if row is None:
            raise not_found("The incident")
        members = await incident_members(conn, incident_id)
        label = await _labels(conn, row["service_id"])
    return await reports.write_report(
        ctx.db,
        client,
        tenant_id=principal.tenant_id,
        incident_id=incident_id,
        user_id=principal.user_id,
        detections=members,
        timeline=[entry_from_json(entry) for entry in row["timeline"]],
        label=label,
        now=ctx.clock.now(),
        regenerate=regenerate,
    )


async def after_triage(conn: Conn, incident_id: UUID, now: datetime) -> None:
    """Recompute state, severity, title and timeline after the status of a detection changed."""
    row = await repository.lock_incident(conn, incident_id)
    if row is None:
        return
    incident = incident_from_row(row)
    members = await incident_members(conn, incident_id)
    state_after_triage(incident, members, now)
    traffic = next((entry for entry in incident.timeline if entry.id == "traffic"), None)
    refresh(incident, members, traffic, await _labels(conn, row["service_id"]))
    await update_incident(conn, incident, now)
