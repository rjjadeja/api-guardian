"""Life cycle of detections: an episode is a run of firing windows. No input or output."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from app.core.clock import MINUTE
from app.core.schemas import Severity
from app.detection.types import Candidate, DetectionType, Scope, SubjectKind

EPISODE_GAP = timedelta(minutes=10)
EVIDENCE_ALWAYS = 30
EVIDENCE_EVERY = 5


@dataclass(frozen=True)
class Evidence:
    window_end: datetime
    observed: float
    expected_low: float | None
    expected_high: float | None
    score: float | None
    rows: Sequence[Mapping[str, Any]]


@dataclass
class Detection:
    id: UUID
    type: DetectionType
    variant: str
    subject_kind: SubjectKind
    subject_key: str
    endpoint_id: int | None
    dedup_key: str
    severity: Severity
    title: str
    metric: str
    unit: str
    observed_value: float
    expected_low: float | None
    expected_high: float | None
    score: float | None
    threshold_value: float
    baseline_scope: Scope | None
    window_minutes: int
    onset_at: datetime
    first_window_end: datetime
    last_window_end: datetime
    detected_at: datetime
    status: str = "OPEN"
    resolution_reason: str | None = None
    ended_at: datetime | None = None
    triaged_at: datetime | None = None
    incident_id: UUID | None = None

    @property
    def is_untouched(self) -> bool:
        return self.status == "OPEN" and self.triaged_at is None

    def covers(self, window_end: datetime) -> bool:
        """Whether a window belongs to this episode or directly beside it."""
        return self.first_window_end - EPISODE_GAP <= window_end <= self.last_window_end + EPISODE_GAP


@dataclass
class Changes:
    """What has to be written after an evaluation."""

    created: list[Detection] = field(default_factory=list)
    updated: dict[UUID, Detection] = field(default_factory=dict)
    escalated: list[Detection] = field(default_factory=list)  # LOW before, at least MEDIUM now
    evidence: list[tuple[UUID, Evidence]] = field(default_factory=list)
    removed_evidence: list[tuple[UUID, datetime]] = field(default_factory=list)

    def touch(self, detection: Detection) -> None:
        self.updated[detection.id] = detection

    @property
    def is_empty(self) -> bool:
        return not (self.created or self.updated or self.evidence or self.removed_evidence)


def evidence_of(candidate: Candidate, window_end: datetime) -> Evidence:
    return Evidence(
        window_end,
        candidate.observed,
        candidate.expected_low,
        candidate.expected_high,
        candidate.score,
        candidate.rows,
    )


def keeps_evidence(detection: Detection, window_end: datetime) -> bool:
    """Every window of the first half hour, afterwards every fifth minute."""
    number = (window_end - detection.first_window_end) // MINUTE
    return number < EVIDENCE_ALWAYS or window_end.minute % EVIDENCE_EVERY == 0


def end_finished(detections: Iterable[Detection], window_end: datetime, changes: Changes) -> None:
    for detection in detections:
        if detection.ended_at is None and window_end - detection.last_window_end > EPISODE_GAP:
            detection.ended_at = detection.last_window_end
            changes.touch(detection)


def start_episode(candidate: Candidate, window_end: datetime, now: datetime) -> Detection:
    return Detection(
        id=uuid4(),
        type=candidate.type,
        variant=candidate.variant,
        subject_kind=candidate.subject_kind,
        subject_key=candidate.subject_key,
        endpoint_id=candidate.endpoint_id,
        dedup_key=candidate.dedup_key,
        severity=candidate.severity,
        title=candidate.title,
        metric=candidate.metric,
        unit=candidate.unit,
        observed_value=candidate.observed,
        expected_low=candidate.expected_low,
        expected_high=candidate.expected_high,
        score=candidate.score,
        threshold_value=candidate.threshold,
        baseline_scope=candidate.baseline_scope,
        window_minutes=candidate.window_minutes,
        onset_at=window_end - timedelta(minutes=candidate.window_minutes),
        first_window_end=window_end,
        last_window_end=window_end,
        detected_at=now,
    )


def extend(detection: Detection, candidate: Candidate, window_end: datetime, changes: Changes) -> None:
    detection.first_window_end = min(detection.first_window_end, window_end)
    detection.last_window_end = max(detection.last_window_end, window_end)
    lowest_matters = detection.type is DetectionType.TRAFFIC_DROP
    more_extreme = (
        candidate.observed < detection.observed_value
        if lowest_matters
        else candidate.observed > detection.observed_value
    )
    if more_extreme:
        detection.observed_value = candidate.observed
        detection.expected_low = candidate.expected_low
        detection.expected_high = candidate.expected_high
        detection.score = candidate.score
        detection.threshold_value = candidate.threshold
        detection.baseline_scope = candidate.baseline_scope
    if candidate.severity.rank > detection.severity.rank:
        if detection.severity is Severity.LOW:
            changes.escalated.append(detection)
        detection.severity = candidate.severity
    changes.touch(detection)


def apply_candidates(
    detections: list[Detection],
    candidates: Sequence[Candidate],
    window_end: datetime,
    now: datetime,
    seen_endpoints: frozenset[str],
) -> Changes:
    """Apply the result of the newest window. New detections are appended to `detections`.

    `seen_endpoints` holds the keys of all NEW_ENDPOINT detections ever raised for the service.
    """
    changes = Changes()
    end_finished(detections, window_end, changes)
    live = {d.dedup_key: d for d in detections if d.ended_at is None}
    for candidate in candidates:
        detection = live.get(candidate.dedup_key)
        if detection is not None:
            extend(detection, candidate, window_end, changes)
        elif candidate.type is DetectionType.NEW_ENDPOINT and candidate.dedup_key in seen_endpoints:
            continue
        else:
            detection = start_episode(candidate, window_end, now)
            detections.append(detection)
            changes.created.append(detection)
        if keeps_evidence(detection, window_end):
            changes.evidence.append((detection.id, evidence_of(candidate, window_end)))
    return changes


def reapply_candidates(
    detections: list[Detection],
    candidates: Sequence[Candidate],
    window_end: datetime,
    now: datetime,
    seen_endpoints: frozenset[str],
    evidence_windows: Mapping[UUID, set[datetime]],
) -> Changes:
    """Correct an earlier window after late events. Applying it twice changes nothing more.

    `evidence_windows` holds the stored window ends of the given detections.
    """
    changes = Changes()
    firing = {candidate.dedup_key: candidate for candidate in candidates}
    for detection in detections:
        windows = evidence_windows.get(detection.id, set())
        if detection.dedup_key in firing or window_end not in windows or not detection.is_untouched:
            continue
        changes.removed_evidence.append((detection.id, window_end))
        changes.touch(detection)
        remaining = windows - {window_end}
        if remaining:
            detection.first_window_end = min(remaining)
            detection.last_window_end = max(remaining)
        else:
            detection.status = "RESOLVED"
            detection.resolution_reason = "LATE_DATA"
            detection.ended_at = detection.ended_at or detection.last_window_end
    for key, candidate in firing.items():
        same = [d for d in detections if d.dedup_key == key]
        found = next((d for d in same if d.covers(window_end)), None) or next(
            (d for d in same if d.ended_at is None), None
        )
        if found is None:
            if candidate.type is DetectionType.NEW_ENDPOINT and key in seen_endpoints:
                continue
            detection = start_episode(candidate, window_end, now)
            detections.append(detection)
            changes.created.append(detection)
        elif window_end in evidence_windows.get(found.id, set()) or not found.is_untouched:
            continue
        else:
            detection = found
            extend(detection, candidate, window_end, changes)
        if keeps_evidence(detection, window_end):
            changes.evidence.append((detection.id, evidence_of(candidate, window_end)))
    return changes
