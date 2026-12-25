from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import AwareDatetime

from app.auth.dependencies import Analyst, CurrentUser
from app.context import Context
from app.core.pagination import Page, Paging
from app.core.schemas import Severity
from app.detection import service
from app.detection.schemas import (
    DetectionDetail,
    DetectionOut,
    DetectionStatus,
    DetectionTriageResult,
    DetectionUpdate,
    DetectorList,
    DetectorOut,
    DetectorUpdate,
)
from app.detection.types import DetectionType

router = APIRouter(tags=["detections"])


@router.get("/detections", operation_id="listDetections")
async def list_detections(
    ctx: Context,
    principal: CurrentUser,
    paging: Paging,
    service_id: Annotated[UUID | None, Query()] = None,
    type_: Annotated[list[DetectionType] | None, Query(alias="type")] = None,
    severity: Annotated[list[Severity] | None, Query()] = None,
    status: Annotated[list[DetectionStatus] | None, Query()] = None,
    endpoint_id: Annotated[int | None, Query(ge=1, le=2**31 - 1)] = None,
    incident_id: Annotated[UUID | None, Query()] = None,
    from_: Annotated[AwareDatetime | None, Query(alias="from")] = None,
    to: Annotated[AwareDatetime | None, Query()] = None,
) -> Page[DetectionOut]:
    filters = {
        "service_id": service_id,
        "types": type_,
        "severities": severity,
        "statuses": status,
        "endpoint_id": endpoint_id,
        "incident_id": incident_id,
        "since": from_,
        "until": to,
    }
    return await service.list_detections(ctx, principal, filters, paging)


@router.get("/detections/{detection_id}", operation_id="getDetection")
async def get_detection(ctx: Context, principal: CurrentUser, detection_id: UUID) -> DetectionDetail:
    return await service.get_detection(ctx, principal, detection_id)


@router.patch("/detections/{detection_id}", operation_id="updateDetection")
async def update_detection(
    ctx: Context, principal: Analyst, detection_id: UUID, body: DetectionUpdate
) -> DetectionTriageResult:
    return await service.triage(ctx, principal, detection_id, body)


@router.get("/services/{service_id}/detectors", operation_id="listDetectors")
async def list_detectors(ctx: Context, principal: CurrentUser, service_id: UUID) -> DetectorList:
    return await service.list_detectors(ctx, principal, service_id)


@router.patch("/services/{service_id}/detectors/{detector}", operation_id="updateDetector")
async def update_detector(
    ctx: Context, principal: Analyst, service_id: UUID, detector: DetectionType, body: DetectorUpdate
) -> DetectorOut:
    return await service.update_detector(ctx, principal, service_id, detector, body)
