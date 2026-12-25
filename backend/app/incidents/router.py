from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import AwareDatetime

from app.ai.schemas import ReportOut, ReportRequest
from app.auth.dependencies import Analyst, CurrentUser
from app.context import Context
from app.core.pagination import Page, Paging
from app.core.schemas import Severity
from app.incidents import service
from app.incidents.model import IncidentState
from app.incidents.schemas import IncidentDetail, IncidentOut

router = APIRouter(prefix="/incidents", tags=["incidents"])


@router.get("", operation_id="listIncidents")
async def list_incidents(
    ctx: Context,
    principal: CurrentUser,
    paging: Paging,
    service_id: Annotated[UUID | None, Query()] = None,
    state: Annotated[list[IncidentState] | None, Query()] = None,
    severity: Annotated[list[Severity] | None, Query()] = None,
    from_: Annotated[AwareDatetime | None, Query(alias="from")] = None,
    to: Annotated[AwareDatetime | None, Query()] = None,
) -> Page[IncidentOut]:
    filters = {
        "service_id": service_id,
        "states": state,
        "severities": severity,
        "since": from_,
        "until": to,
    }
    return await service.list_incidents(ctx, principal, filters, paging)


@router.get("/{incident_id}", operation_id="getIncident")
async def get_incident(ctx: Context, principal: CurrentUser, incident_id: UUID) -> IncidentDetail:
    return await service.get_incident(ctx, principal, incident_id)


@router.post("/{incident_id}/report", operation_id="createIncidentReport")
async def create_report(
    ctx: Context,
    request: Request,
    principal: Analyst,
    incident_id: UUID,
    body: ReportRequest | None = None,
) -> ReportOut:
    regenerate = body.regenerate if body else False
    return await service.create_report(
        ctx, request.app.state.model_client, principal, incident_id, regenerate=regenerate
    )
