"""Effective thresholds: a base value raised by recent false positives, within limits."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from uuid import UUID

from app.core.db import Conn, Row, execute, fetch_all, fetch_one, fetch_value
from app.detection.defaults import THRESHOLDS
from app.detection.types import DetectionType

FEEDBACK_AGE = timedelta(days=90)


def effective_threshold(detector: DetectionType, manual: float | None, false_positives: int) -> float:
    spec = THRESHOLDS[detector]
    return spec.effective(spec.default if manual is None else manual, false_positives)


async def stored_thresholds(conn: Conn, service_id: UUID) -> dict[DetectionType, Row]:
    rows = await fetch_all(conn, "SELECT * FROM detector_threshold WHERE service_id = :id", id=service_id)
    return {DetectionType(row["detector"]): row for row in rows}


async def effective_thresholds(conn: Conn, service_id: UUID) -> Mapping[DetectionType, float]:
    stored = await stored_thresholds(conn, service_id)
    return {
        detector: float(stored[detector]["effective_value"]) if detector in stored else spec.default
        for detector, spec in THRESHOLDS.items()
    }


async def recalculate(conn: Conn, service_id: UUID, detector: DetectionType, now: datetime) -> Row:
    """Derive the threshold from the feedback that currently counts, with the row locked."""
    await execute(
        conn,
        """INSERT INTO detector_threshold (service_id, detector, effective_value, updated_at)
           VALUES (:service_id, :detector, :value, :now) ON CONFLICT DO NOTHING""",
        service_id=service_id,
        detector=detector,
        value=THRESHOLDS[detector].default,
        now=now,
    )
    row = await fetch_one(
        conn,
        "SELECT * FROM detector_threshold WHERE service_id = :id AND detector = :detector FOR UPDATE",
        id=service_id,
        detector=detector,
    )
    assert row is not None
    since = now - FEEDBACK_AGE
    if row["manual_set_at"] is not None:
        since = max(since, row["manual_set_at"])
    count = int(
        await fetch_value(
            conn,
            """SELECT count(*) FROM detection WHERE service_id = :id AND type = :detector
                 AND status = 'FALSE_POSITIVE' AND triaged_at >= :since""",
            id=service_id,
            detector=detector,
            since=since,
        )
    )
    updated = await fetch_one(
        conn,
        """UPDATE detector_threshold SET fp_count = :count, effective_value = :value, updated_at = :now
           WHERE service_id = :id AND detector = :detector RETURNING *""",
        id=service_id,
        detector=detector,
        count=count,
        value=effective_threshold(detector, row["manual_value"], count),
        now=now,
    )
    assert updated is not None
    return updated


async def set_manual(
    conn: Conn, service_id: UUID, detector: DetectionType, value: float | None, now: datetime
) -> Row:
    """A manual value starts counting feedback again; clearing it counts all recent feedback."""
    await recalculate(conn, service_id, detector, now)
    await execute(
        conn,
        """UPDATE detector_threshold SET manual_value = CAST(:value AS float8),
             manual_set_at = CASE WHEN CAST(:value AS float8) IS NULL THEN NULL
                                  ELSE CAST(:now AS timestamptz) END
           WHERE service_id = :id AND detector = :detector""",
        id=service_id,
        detector=detector,
        value=value,
        now=now,
    )
    return await recalculate(conn, service_id, detector, now)


async def decay(conn: Conn, now: datetime) -> None:
    """Old feedback stops counting after 90 days."""
    for row in await fetch_all(
        conn, "SELECT service_id, detector FROM detector_threshold WHERE fp_count > 0 ORDER BY 1, 2"
    ):
        await recalculate(conn, row["service_id"], DetectionType(row["detector"]), now)
