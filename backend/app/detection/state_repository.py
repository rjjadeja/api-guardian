"""Detections and incidents of one service in the database, as the engine needs them."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, fields
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from app.core.clock import iso
from app.core.db import Conn, Row, execute, fetch_all, fetch_one
from app.core.schemas import Severity
from app.detection.engine import Outcome
from app.detection.episodes import EPISODE_GAP, Detection
from app.detection.types import DetectionType, Scope, SubjectKind
from app.incidents.correlator import INCIDENT_WINDOW
from app.incidents.model import EntryKind, Incident, IncidentState, TimelineEntry

DETECTION_FIELDS = tuple(field.name for field in fields(Detection))
_MUTABLE = (
    "severity", "status", "resolution_reason", "observed_value", "expected_low", "expected_high", "score",
    "threshold_value", "baseline_scope", "first_window_end", "last_window_end", "ended_at", "incident_id",
)  # fmt: skip


def detection_from_row(row: Row) -> Detection:
    values = {name: row[name] for name in DETECTION_FIELDS}
    values["type"] = DetectionType(values["type"])
    values["subject_kind"] = SubjectKind(values["subject_kind"])
    values["severity"] = Severity(values["severity"])
    values["baseline_scope"] = Scope(values["baseline_scope"]) if values["baseline_scope"] else None
    return Detection(**values)


def entry_to_json(entry: TimelineEntry) -> dict[str, Any]:
    return {
        **asdict(entry),
        "at": iso(entry.at),
        "detection_id": str(entry.detection_id) if entry.detection_id else None,
    }


def entry_from_json(raw: Mapping[str, Any]) -> TimelineEntry:
    return TimelineEntry(
        id=raw["id"],
        at=datetime.fromisoformat(raw["at"]),
        kind=EntryKind(raw["kind"]),
        title=raw["title"],
        detail=raw["detail"],
        detection_id=UUID(raw["detection_id"]) if raw["detection_id"] else None,
        endpoint_id=raw["endpoint_id"],
        severity=Severity(raw["severity"]) if raw["severity"] else None,
    )


def incident_from_row(row: Row) -> Incident:
    return Incident(
        id=row["id"],
        title=row["title"],
        severity=Severity(row["severity"]),
        state=IncidentState(row["state"]),
        started_at=row["started_at"],
        last_activity_at=row["last_activity_at"],
        closed_at=row["closed_at"],
        first_degraded_endpoint_id=row["first_degraded_endpoint_id"],
        timeline=[entry_from_json(entry) for entry in row["timeline"]],
    )


async def incident_members(conn: Conn, incident_id: UUID) -> list[Detection]:
    rows = await fetch_all(conn, "SELECT * FROM detection WHERE incident_id = :id", id=incident_id)
    return [detection_from_row(row) for row in rows]


async def update_incident(conn: Conn, incident: Incident, now: datetime) -> None:
    await execute(
        conn,
        """UPDATE incident SET title = :title, severity = :severity, state = :state, started_at = :started_at,
             last_activity_at = :last_activity_at, closed_at = :closed_at, updated_at = :now,
             first_degraded_endpoint_id = :first_degraded_endpoint_id, timeline = CAST(:timeline AS jsonb)
           WHERE id = :id""",
        **_incident_values(incident),
        now=now,
    )


def _incident_values(incident: Incident) -> dict[str, Any]:
    return {
        "id": incident.id,
        "title": incident.title,
        "severity": incident.severity,
        "state": incident.state,
        "started_at": incident.started_at,
        "last_activity_at": incident.last_activity_at,
        "closed_at": incident.closed_at,
        "first_degraded_endpoint_id": incident.first_degraded_endpoint_id,
        "timeline": json.dumps([entry_to_json(entry) for entry in incident.timeline]),
    }


class SqlStateStore:
    def __init__(self, conn: Conn, tenant_id: UUID, service_id: UUID, now: datetime) -> None:
        self._conn = conn
        self._tenant_id = tenant_id
        self._service_id = service_id
        self._now = now

    async def load(self, window_end: datetime) -> tuple[list[Detection], Incident | None]:
        row = await fetch_one(
            self._conn,
            "SELECT * FROM incident WHERE service_id = :id AND state = 'ACTIVE' FOR UPDATE",
            id=self._service_id,
        )
        incident = incident_from_row(row) if row else None
        rows = await fetch_all(
            self._conn,
            """SELECT * FROM detection WHERE service_id = :id
                 AND (ended_at IS NULL OR incident_id = :incident_id OR last_window_end >= :recent)
               ORDER BY first_window_end, id FOR UPDATE""",
            id=self._service_id,
            incident_id=incident.id if incident else None,
            recent=window_end - max(INCIDENT_WINDOW, EPISODE_GAP, timedelta(minutes=15)),
        )
        return [detection_from_row(row) for row in rows], incident

    async def seen_endpoints(self) -> frozenset[str]:
        rows = await fetch_all(
            self._conn,
            "SELECT DISTINCT dedup_key FROM detection WHERE service_id = :id AND type = 'NEW_ENDPOINT'",
            id=self._service_id,
        )
        return frozenset(row["dedup_key"] for row in rows)

    async def evidence_windows(self, detections: Sequence[Detection]) -> dict[UUID, set[datetime]]:
        result: dict[UUID, set[datetime]] = {}
        for row in await fetch_all(
            self._conn,
            "SELECT detection_id, window_end FROM detection_evidence WHERE detection_id = ANY(:ids)",
            ids=[detection.id for detection in detections],
        ):
            result.setdefault(row["detection_id"], set()).add(row["window_end"])
        return result

    async def save(self, outcome: Outcome) -> None:
        incidents, changes = outcome.incidents, outcome.changes
        if incidents.closed is not None:
            await update_incident(self._conn, incidents.closed, self._now)
        if incidents.opened is not None:
            await self._insert_incident(incidents.opened)
        elif incidents.updated is not None:
            await update_incident(self._conn, incidents.updated, self._now)
        for detection in changes.created:
            await self._insert_detection(detection)
        created = {detection.id for detection in changes.created}
        touched = {**changes.updated, **{d.id: d for d in incidents.touched}}
        for detection_id, detection in touched.items():
            if detection_id not in created:
                await self._update_detection(detection)
        for detection_id, window_end in changes.removed_evidence:
            await execute(
                self._conn,
                "DELETE FROM detection_evidence WHERE detection_id = :id AND window_end = :window_end",
                id=detection_id,
                window_end=window_end,
            )
        for detection_id, evidence in changes.evidence:
            await execute(
                self._conn,
                """INSERT INTO detection_evidence
                     (detection_id, window_end, observed, expected_low, expected_high, score, rows)
                   VALUES (:id, :window_end, :observed, :expected_low, :expected_high, :score,
                           CAST(:rows AS jsonb))
                   ON CONFLICT (detection_id, window_end) DO UPDATE SET
                     observed = EXCLUDED.observed, expected_low = EXCLUDED.expected_low,
                     expected_high = EXCLUDED.expected_high, score = EXCLUDED.score, rows = EXCLUDED.rows""",
                id=detection_id,
                window_end=evidence.window_end,
                observed=evidence.observed,
                expected_low=evidence.expected_low,
                expected_high=evidence.expected_high,
                score=evidence.score,
                rows=json.dumps([dict(row) for row in evidence.rows]),
            )

    async def _insert_incident(self, incident: Incident) -> None:
        await execute(
            self._conn,
            """INSERT INTO incident (id, tenant_id, service_id, title, severity, state, started_at,
                 last_activity_at, closed_at, first_degraded_endpoint_id, timeline, created_at, updated_at)
               VALUES (:id, :tenant_id, :service_id, :title, :severity, :state, :started_at,
                 :last_activity_at, :closed_at, :first_degraded_endpoint_id, CAST(:timeline AS jsonb),
                 :now, :now)""",
            **_incident_values(incident),
            tenant_id=self._tenant_id,
            service_id=self._service_id,
            now=self._now,
        )

    async def _insert_detection(self, detection: Detection) -> None:
        columns = [*DETECTION_FIELDS, "tenant_id", "service_id", "created_at", "updated_at"]
        await execute(
            self._conn,
            f"INSERT INTO detection ({', '.join(columns)}) VALUES ({', '.join(f':{c}' for c in columns)})",
            **{name: getattr(detection, name) for name in DETECTION_FIELDS},
            tenant_id=self._tenant_id,
            service_id=self._service_id,
            created_at=self._now,
            updated_at=self._now,
        )

    async def _update_detection(self, detection: Detection) -> None:
        assignments = ", ".join(f"{name} = :{name}" for name in _MUTABLE)
        await execute(
            self._conn,
            f"UPDATE detection SET {assignments}, updated_at = :now WHERE id = :id",
            **{name: getattr(detection, name) for name in _MUTABLE},
            now=self._now,
            id=detection.id,
        )
