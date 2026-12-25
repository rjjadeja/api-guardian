"""Evaluation of one window: detectors, episodes and the incident. Storage is behind two protocols."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from app.core.clock import MINUTE
from app.detection.episodes import Changes, Detection, apply_candidates, reapply_candidates
from app.detection.registry import run_detectors
from app.detection.store import ContributionSubject, RollupStore
from app.detection.types import Baseline, DetectionType, ServiceContext
from app.incidents.correlator import (
    IncidentChanges,
    close_if_quiet,
    correlate,
    members_of,
    refresh,
    state_after_triage,
)
from app.incidents.model import Incident, IncidentState, TimelineEntry
from app.incidents.timeline import (
    CHANGE_LOOKBACK,
    DEGRADING,
    ONSET_LOOKBACK,
    WINDOW,
    find_onset,
    first_degrading,
    preceding_traffic_change,
    traffic_entry,
)


class StateStore(Protocol):
    async def load(self, window_end: datetime) -> tuple[list[Detection], Incident | None]:
        """Detections that the window can still affect, and the active incident."""

    async def seen_endpoints(self) -> frozenset[str]:
        """Keys of all NEW_ENDPOINT detections of the service."""

    async def evidence_windows(self, detections: Sequence[Detection]) -> Mapping[UUID, set[datetime]]: ...

    async def save(self, outcome: Outcome) -> None: ...


@dataclass
class Outcome:
    window_end: datetime
    changes: Changes
    incidents: IncidentChanges

    @property
    def is_empty(self) -> bool:
        i = self.incidents
        return self.changes.is_empty and not (i.opened or i.updated or i.closed or i.touched)


async def evaluate(
    service: ServiceContext,
    store: RollupStore,
    state: StateStore,
    window_end: datetime,
    now: datetime,
    *,
    late: bool = False,
) -> Outcome:
    """Evaluate the window that ends at `window_end`; `late` corrects a window evaluated before."""
    window = await store.window(window_end, service.endpoints)
    candidates = run_detectors(service, window)
    detections, incident = await state.load(window_end)
    seen = (
        await state.seen_endpoints()
        if any(c.type is DetectionType.NEW_ENDPOINT for c in candidates)
        else frozenset[str]()
    )
    if late:
        stored = await state.evidence_windows(detections)
        changes = reapply_candidates(detections, candidates, window_end, now, seen, stored)
    else:
        changes = apply_candidates(detections, candidates, window_end, now, seen)
    for detection in changes.created:
        detection.onset_at = await _onset(service, store, detection)

    closed = None
    if incident is not None and not late and close_if_quiet(incident, detections, window_end):
        for detection in members_of(incident, detections):
            changes.touch(detection)
        refresh(incident, members_of(incident, detections), _stored_traffic(incident), service.label)
        closed, incident = incident, None
    incident, result = correlate(incident, detections, changes, window_end)
    result.closed = closed
    if incident is not None and (result.opened or result.updated):
        members = members_of(incident, detections)
        if late:
            state_after_triage(incident, members, window_end)
            if incident.state is not IncidentState.ACTIVE:
                result.closed, result.updated = incident, None
        refresh(incident, members, await _traffic_before(service, store, members), service.label)
    outcome = Outcome(window_end, changes, result)
    if not outcome.is_empty:
        await state.save(outcome)
    return outcome


def _baseline_of(service: ServiceContext, detection: Detection) -> Baseline | None:
    if detection.endpoint_id is None:
        return None
    is_latency = detection.type is DetectionType.LATENCY_DRIFT
    return service.baselines.endpoint(
        detection.endpoint_id, f"ln_{detection.metric}" if is_latency else detection.metric
    )


async def _onset(service: ServiceContext, store: RollupStore, detection: Detection) -> datetime:
    end = detection.first_window_end
    window_start = end - timedelta(minutes=detection.window_minutes)
    baseline = _baseline_of(service, detection) if detection.type in DEGRADING else None
    if baseline is not None and detection.endpoint_id is not None:
        minutes = await store.endpoint_minutes(detection.endpoint_id, end - ONSET_LOOKBACK, end)
        observed = detection.observed_value
        if detection.type is DetectionType.LATENCY_DRIFT:
            observed = math.log(max(1.0, observed))
        return find_onset(minutes, detection.metric, baseline.median, observed) or window_start
    subject = ContributionSubject(
        detection.type,
        detection.variant,
        detection.subject_kind,
        detection.subject_key,
        detection.endpoint_id,
    )
    return await store.first_contribution(subject, window_start, end) or window_start


async def _traffic_before(
    service: ServiceContext, store: RollupStore, members: Sequence[Detection]
) -> TimelineEntry | None:
    first = first_degrading(members)
    if first is None:
        return None
    onset = first.onset_at
    per_minute = await store.service_minutes(onset - CHANGE_LOOKBACK - WINDOW, onset + MINUTE)
    change = preceding_traffic_change(per_minute, service.baselines.service("requests_5m"), onset)
    return traffic_entry(change, onset)


def _stored_traffic(incident: Incident) -> TimelineEntry | None:
    return next((entry for entry in incident.timeline if entry.id == "traffic"), None)
