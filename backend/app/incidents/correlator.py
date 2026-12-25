"""Grouping of detections into incidents. Pure rules over the objects given."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import uuid4

from app.core.schemas import Severity
from app.detection.episodes import Changes, Detection
from app.incidents.model import Incident, IncidentState, TimelineEntry
from app.incidents.timeline import Label, build_timeline, first_degrading, incident_title

INCIDENT_WINDOW = timedelta(minutes=15)
MAX_LENGTH = timedelta(hours=24)


@dataclass
class IncidentChanges:
    opened: Incident | None = None
    updated: Incident | None = None
    closed: Incident | None = None
    touched: list[Detection] = field(default_factory=list)


def members_of(incident: Incident, detections: Sequence[Detection]) -> list[Detection]:
    return [detection for detection in detections if detection.incident_id == incident.id]


def close_if_quiet(incident: Incident, detections: Sequence[Detection], window_end: datetime) -> bool:
    """Close an incident without recent activity, or one that has lasted a whole day."""
    too_long = window_end - incident.started_at >= MAX_LENGTH
    if window_end - incident.last_activity_at < INCIDENT_WINDOW and not too_long:
        return False
    incident.state = IncidentState.CLOSED
    incident.closed_at = window_end
    if too_long:
        # The pattern starts a new episode, and so a new incident, with its next firing window.
        for detection in members_of(incident, detections):
            detection.ended_at = detection.ended_at or detection.last_window_end
    return True


def correlate(
    incident: Incident | None, detections: Sequence[Detection], changes: Changes, window_end: datetime
) -> tuple[Incident | None, IncidentChanges]:
    """Attach new detections to the active incident or open one. Returns the active incident."""
    result = IncidentChanges()
    new = [d for d in [*changes.created, *changes.escalated] if d.incident_id is None and d.status == "OPEN"]
    if incident is not None:
        for detection in new:
            detection.incident_id = incident.id
        result.touched = new
        if new or any(d.incident_id == incident.id for d in changes.updated.values()):
            result.updated = incident
        return incident, result
    if not any(d.severity.rank >= Severity.MEDIUM.rank for d in new):
        return None, result
    earlier = [
        d
        for d in detections
        if d.incident_id is None
        and d.status == "OPEN"
        and d not in new
        and window_end - d.last_window_end <= INCIDENT_WINDOW
    ]
    incident = Incident(
        id=uuid4(),
        title="",
        severity=Severity.LOW,
        state=IncidentState.ACTIVE,
        started_at=window_end,
        last_activity_at=window_end,
    )
    result.opened = incident
    result.touched = [*new, *earlier]
    for detection in result.touched:
        detection.incident_id = incident.id
    return incident, result


def refresh(
    incident: Incident, members: Sequence[Detection], traffic: TimelineEntry | None, label: Label
) -> None:
    """Derive every summary field from the detections of the incident."""
    if not members:
        return
    counted = [d for d in members if d.status != "FALSE_POSITIVE"] or list(members)
    first = first_degrading(counted)
    incident.started_at = min(d.onset_at for d in members)
    incident.last_activity_at = max(d.last_window_end for d in members)
    incident.severity = max((d.severity for d in counted), key=lambda s: s.rank)
    incident.title = incident_title(counted)
    incident.first_degraded_endpoint_id = first.endpoint_id if first else None
    incident.timeline = build_timeline(members, traffic, incident.closed_at, label)


def state_after_triage(incident: Incident, members: Sequence[Detection], now: datetime) -> None:
    """A person has changed a status. A finished incident never becomes active again."""
    statuses = {d.status for d in members}
    if statuses == {"FALSE_POSITIVE"}:
        incident.state = IncidentState.DISMISSED
    elif incident.state is IncidentState.DISMISSED or statuses <= {"RESOLVED", "FALSE_POSITIVE"}:
        incident.state = IncidentState.CLOSED
    if incident.state is not IncidentState.ACTIVE and incident.closed_at is None:
        incident.closed_at = now
