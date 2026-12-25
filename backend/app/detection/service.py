from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from app.auth.dependencies import Principal
from app.context import AppContext
from app.core.db import Conn, Row
from app.core.pagination import Page, PageRequest
from app.core.problems import ProblemError, not_found
from app.core.schemas import SubjectOut
from app.detection import repository, thresholds
from app.detection.defaults import THRESHOLDS
from app.detection.schemas import (
    DetectionDetail,
    DetectionOut,
    DetectionTriageResult,
    DetectionUpdate,
    DetectorList,
    DetectorOut,
    DetectorUpdate,
    EvidenceOut,
)
from app.detection.types import DetectionType
from app.incidents import service as incidents
from app.services.service import require_service
from app.stream.publisher import StreamPublisher

TRANSITIONS: Mapping[str, frozenset[str]] = {
    "OPEN": frozenset({"ACKNOWLEDGED", "FALSE_POSITIVE", "RESOLVED"}),
    "ACKNOWLEDGED": frozenset({"RESOLVED", "FALSE_POSITIVE", "OPEN"}),
    "RESOLVED": frozenset({"OPEN", "FALSE_POSITIVE"}),
    "FALSE_POSITIVE": frozenset({"OPEN"}),
}
BASELINE_AGE = timedelta(days=28)
_BASELINE_NEEDED = {
    DetectionType.TRAFFIC_SPIKE: "SERVICE:requests_5m",
    DetectionType.TRAFFIC_DROP: "SERVICE:requests_5m",
    DetectionType.ERROR_SPIKE: "ENDPOINT:ratio_5xx_5m",
    DetectionType.LATENCY_DRIFT: "ENDPOINT:ln_p95_5m",
    DetectionType.DESTRUCTIVE_BURST: "PEERS:deletes_5m",
    DetectionType.CROSS_TENANT_ACCESS: "PEERS:owners_15m",
}


def subject_out(row: Row) -> SubjectOut:
    endpoint = f"{row['endpoint_method']} {row['endpoint_route']}" if row["endpoint_method"] else ""
    label = {"SERVICE": "Whole service", "ENDPOINT": endpoint or "Unknown endpoint"}.get(
        row["subject_kind"], row["subject_key"]
    )
    return SubjectOut(
        kind=row["subject_kind"], key=row["subject_key"], endpoint_id=row["endpoint_id"], label=label
    )


def detection_out(row: Row) -> DetectionOut:
    return DetectionOut.model_validate({**row, "subject": subject_out(row)})


async def _detail(conn: Conn, row: Row) -> DetectionDetail:
    evidence = [EvidenceOut.model_validate(dict(e)) for e in await repository.evidence(conn, row["id"])]
    return DetectionDetail.model_validate(
        {
            **row,
            "subject": subject_out(row),
            "triaged_by": row["triaged_by_name"],
            "evidence": evidence,
        }
    )


async def list_detections(
    ctx: AppContext, principal: Principal, filters: dict[str, Any], paging: PageRequest
) -> Page[DetectionOut]:
    async with ctx.db.begin() as conn:
        total, rows = await repository.list_detections(
            conn, principal.tenant_id, filters, paging.page_size, paging.offset
        )
    items = [detection_out(row) for row in rows]
    return Page(page=paging.page, page_size=paging.page_size, total=total, items=items)


async def get_detection(ctx: AppContext, principal: Principal, detection_id: UUID) -> DetectionDetail:
    async with ctx.db.begin() as conn:
        row = await repository.get_detection(conn, principal.tenant_id, detection_id)
        if row is None:
            raise not_found("The detection")
        return await _detail(conn, row)


async def triage(
    ctx: AppContext, principal: Principal, detection_id: UUID, request: DetectionUpdate
) -> DetectionTriageResult:
    now = ctx.clock.now()
    async with ctx.db.begin() as conn:
        found = await repository.get_detection(conn, principal.tenant_id, detection_id)
        if found is None:
            raise not_found("The detection")
        service_id, detector = found["service_id"], DetectionType(found["type"])
        await repository.lock_service(conn, service_id)
        row = await repository.get_detection(conn, principal.tenant_id, detection_id)
        if row is None:
            raise not_found("The detection")
        gives_note = "note" in request.model_fields_set
        changed = request.status != row["status"]
        if changed:
            if request.status not in TRANSITIONS[row["status"]]:
                raise ProblemError(
                    "invalid-transition", f"{row['status']} cannot change to {request.status}."
                )
            await repository.set_status(
                conn,
                detection_id,
                request.status,
                request.note,
                principal.user_id,
                now,
                keep_note=not gives_note,
            )
        elif gives_note:
            await repository.set_note(conn, detection_id, request.note, now)
        threshold = await thresholds.recalculate(conn, service_id, detector, now)
        if changed and row["incident_id"] is not None:
            await incidents.after_triage(conn, row["incident_id"], now)
        row = await repository.get_detection(conn, principal.tenant_id, detection_id)
        assert row is not None
        result = DetectionTriageResult(
            detection=await _detail(conn, row),
            detector=await _detector(conn, service_id, detector, threshold, ctx.clock.now() - BASELINE_AGE),
        )
    if changed:
        publisher = StreamPublisher(ctx)
        await publisher.detections(
            service_id, {detection_id: "resolved" if request.status == "RESOLVED" else "updated"}
        )
        if row["incident_id"] is not None:
            await publisher.incidents(service_id, {row["incident_id"]: "updated"})
    return result


def _state(detector: DetectionType, facts: Row) -> str:
    learned = facts["learning_completed_at"] is not None
    if detector is DetectionType.CROSS_TENANT_ACCESS and not facts["has_owners"]:
        return "NOT_CONFIGURED"
    if needed := _BASELINE_NEEDED.get(detector):
        ready = needed in facts["baselines"]
    elif detector is DetectionType.BEHAVIOURAL_OUTLIER:
        ready = learned and facts["has_model"]
    elif detector is DetectionType.UNAUTHENTICATED_SUCCESS:
        ready = learned or facts["has_expectations"]
    elif detector in {DetectionType.NEW_ENDPOINT, DetectionType.QUIET_ENDPOINT}:
        ready = learned
    else:
        ready = facts["first_event_at"] is not None
    return "ACTIVE" if ready else "INSUFFICIENT_DATA"


def _detector_out(detector: DetectionType, stored: Row | None, facts: Row) -> DetectorOut:
    spec = THRESHOLDS[detector]
    return DetectorOut.model_validate(
        {
            "type": detector,
            "state": _state(detector, facts),
            "unit": spec.unit,
            "default_value": spec.default,
            "manual_value": stored["manual_value"] if stored else None,
            "effective_value": stored["effective_value"] if stored else spec.default,
            "minimum": spec.minimum,
            "maximum": spec.maximum,
            "false_positive_count": stored["fp_count"] if stored else 0,
        }
    )


async def _detector(
    conn: Conn, service_id: UUID, detector: DetectionType, stored: Row | None, oldest: datetime
) -> DetectorOut:
    return _detector_out(detector, stored, await repository.detector_facts(conn, service_id, oldest))


async def list_detectors(ctx: AppContext, principal: Principal, service_id: UUID) -> DetectorList:
    async with ctx.db.begin() as conn:
        await require_service(conn, principal.tenant_id, service_id)
        facts = await repository.detector_facts(conn, service_id, ctx.clock.now() - BASELINE_AGE)
        stored = await thresholds.stored_thresholds(conn, service_id)
    return DetectorList(items=[_detector_out(d, stored.get(d), facts) for d in DetectionType])


async def update_detector(
    ctx: AppContext,
    principal: Principal,
    service_id: UUID,
    detector: DetectionType,
    request: DetectorUpdate,
) -> DetectorOut:
    spec, value = THRESHOLDS[detector], request.manual_value
    if value is not None and not spec.minimum <= value <= spec.maximum:
        raise ProblemError(
            "validation-error",
            "One or more fields are invalid.",
            errors=[
                {"field": "manual_value", "message": f"must be between {spec.minimum} and {spec.maximum}"}
            ],
        )
    now = ctx.clock.now()
    async with ctx.db.begin() as conn:
        await require_service(conn, principal.tenant_id, service_id)
        stored = await thresholds.set_manual(conn, service_id, detector, value, now)
        return await _detector(conn, service_id, detector, stored, now - BASELINE_AGE)
