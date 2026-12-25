"""Episodes, grouping into incidents and the order of the timeline."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from app.core.schemas import Severity
from app.detection.episodes import (
    Changes,
    Detection,
    apply_candidates,
    keeps_evidence,
    reapply_candidates,
)
from app.detection.store import EndpointMinute
from app.detection.types import Candidate, DetectionType, SubjectKind
from app.incidents import correlator
from app.incidents.model import EntryKind, IncidentState
from app.incidents.timeline import find_onset, first_degrading, preceding_traffic_change, traffic_entry

from .builders import END, base, detection

D = DetectionType
MINUTE = timedelta(minutes=1)
NOW = END + timedelta(seconds=20)
NONE: frozenset[str] = frozenset()


def candidate(severity: Severity = Severity.MEDIUM, observed: float = 40, **changes: Any) -> Candidate:
    values: dict[str, Any] = {
        "type": D.AUTH_FAILURE_BURST, "subject_kind": SubjectKind.CLIENT, "subject_key": "client-1",
        "title": "Many failed authentications from client client-1 flagged for review",
        "metric": "auth_failures_5m", "unit": "count", "threshold": 30, "window_minutes": 5, **changes,
    }  # fmt: skip
    return Candidate(severity=severity, observed=observed, **values)


def label(endpoint_id: int) -> str:
    return f"GET /route-{endpoint_id}"


class TestEpisodes:
    def test_one_detection_for_a_pattern_that_goes_on(self) -> None:
        known: list[Detection] = []
        for n in range(20):
            apply_candidates(known, [candidate(observed=40 + n)], END + n * MINUTE, NOW, NONE)
        assert len(known) == 1
        assert known[0].observed_value == 59
        assert known[0].last_window_end == END + 19 * MINUTE

    def test_a_pause_of_ten_minutes_is_bridged(self) -> None:
        known: list[Detection] = []
        apply_candidates(known, [candidate()], END, NOW, NONE)
        apply_candidates(known, [], END + 9 * MINUTE, NOW, NONE)
        apply_candidates(known, [candidate()], END + 10 * MINUTE, NOW, NONE)
        assert len(known) == 1

    def test_a_longer_pause_starts_a_new_episode(self) -> None:
        known: list[Detection] = []
        apply_candidates(known, [candidate()], END, NOW, NONE)
        changes = apply_candidates(known, [candidate()], END + 11 * MINUTE, NOW, NONE)
        assert len(changes.created) == 1
        assert known[0].ended_at == END

    def test_severity_only_rises(self) -> None:
        known: list[Detection] = []
        apply_candidates(known, [candidate(Severity.LOW)], END, NOW, NONE)
        changes = apply_candidates(known, [candidate(Severity.HIGH)], END + MINUTE, NOW, NONE)
        assert changes.escalated == known
        apply_candidates(known, [candidate(Severity.LOW)], END + 2 * MINUTE, NOW, NONE)
        assert known[0].severity is Severity.HIGH

    def test_new_endpoint_is_reported_once(self) -> None:
        item = candidate(type=D.NEW_ENDPOINT, subject_kind=SubjectKind.ENDPOINT, endpoint_id=3)
        assert apply_candidates([], [item], END, NOW, frozenset({item.dedup_key})).is_empty

    def test_evidence_becomes_sparse(self) -> None:
        item = detection()
        kept = [n for n in range(60) if keeps_evidence(item, END + n * MINUTE)]
        assert kept == [*range(30), 30, 35, 40, 45, 50, 55]


class TestLateData:
    def test_a_detection_that_was_wrong_is_resolved(self) -> None:
        item = detection()
        changes = reapply_candidates([item], [], END, NOW, NONE, {item.id: {END}})
        assert (item.status, item.resolution_reason) == ("RESOLVED", "LATE_DATA")
        assert changes.removed_evidence == [(item.id, END)]

    def test_one_of_several_windows_was_wrong(self) -> None:
        item = detection(last_window_end=END + 2 * MINUTE)
        stored = {item.id: {END, END + MINUTE, END + 2 * MINUTE}}
        reapply_candidates([item], [], END, NOW, NONE, stored)
        assert (item.status, item.first_window_end) == ("OPEN", END + MINUTE)

    def test_a_handled_detection_stays(self) -> None:
        item = detection(status="ACKNOWLEDGED", triaged_at=NOW)
        assert reapply_candidates([item], [], END, NOW, NONE, {item.id: {END}}).is_empty

    def test_late_events_can_reveal_a_pattern_and_repeating_changes_nothing(self) -> None:
        known: list[Detection] = []
        assert len(reapply_candidates(known, [candidate()], END, NOW, NONE, {}).created) == 1
        stored = {known[0].id: {END}}
        assert reapply_candidates(known, [candidate()], END, NOW, NONE, stored).is_empty


def grouped(*detections: Detection, at: Any = END) -> tuple[Any, correlator.IncidentChanges]:
    changes = Changes(created=list(detections))
    incident, result = correlator.correlate(None, list(detections), changes, at)
    if incident:
        correlator.refresh(incident, list(detections), None, label)
    return incident, result


class TestCorrelator:
    def test_low_detections_do_not_open_an_incident(self) -> None:
        incident, result = grouped(detection(severity=Severity.LOW))
        assert incident is None
        assert result.opened is None

    def test_an_earlier_low_detection_joins(self) -> None:
        low = detection(D.LATENCY_DRIFT, severity=Severity.LOW, metric="p95_5m", unit="ms",
                        last_window_end=END - 5 * MINUTE)  # fmt: skip
        high = detection()
        incident, _ = correlator.correlate(None, [low, high], Changes(created=[high]), END)
        assert incident is not None
        assert low.incident_id == high.incident_id == incident.id

    def test_new_detections_join_the_active_incident(self) -> None:
        first = detection()
        incident, _ = grouped(first)
        second = detection(endpoint_id=2, subject_key="2")
        same, result = correlator.correlate(
            incident, [first, second], Changes(created=[second]), END + MINUTE
        )
        assert same is incident
        assert result.opened is None
        assert second.incident_id == incident.id

    def test_closes_after_a_quiet_quarter_of_an_hour(self) -> None:
        item = detection()
        incident, _ = grouped(item)
        assert not correlator.close_if_quiet(incident, [item], END + 14 * MINUTE)
        assert correlator.close_if_quiet(incident, [item], END + 15 * MINUTE)
        assert incident.state is IncidentState.CLOSED

    def test_never_longer_than_a_day(self) -> None:
        item = detection(last_window_end=END + timedelta(hours=24))
        incident, _ = grouped(item)
        assert correlator.close_if_quiet(incident, [item], END + timedelta(hours=24))
        assert item.ended_at is not None

    @pytest.mark.parametrize(
        ("statuses", "state"),
        [
            (("OPEN", "FALSE_POSITIVE"), IncidentState.ACTIVE),
            (("RESOLVED", "FALSE_POSITIVE"), IncidentState.CLOSED),
            (("FALSE_POSITIVE", "FALSE_POSITIVE"), IncidentState.DISMISSED),
        ],
    )
    def test_state_follows_the_handling(self, statuses: tuple[str, str], state: IncidentState) -> None:
        members = [detection(status=status) for status in statuses]
        incident, _ = grouped(*[detection()])
        correlator.state_after_triage(incident, members, NOW)
        assert incident.state is state

    def test_a_dismissed_incident_does_not_become_active_again(self) -> None:
        incident, _ = grouped(detection())
        incident.state = IncidentState.DISMISSED
        correlator.state_after_triage(incident, [detection()], NOW)
        assert incident.state is IncidentState.CLOSED


class TestTimeline:
    def test_first_slow_endpoint_leads(self) -> None:
        slow = detection(D.LATENCY_DRIFT, metric="p95_5m", unit="ms", observed_value=900, expected_high=200,
                         onset_at=END - 9 * MINUTE)  # fmt: skip
        follower = detection(
            D.LATENCY_DRIFT,
            endpoint_id=2,
            subject_key="2",
            metric="p95_5m",
            unit="ms",
            onset_at=END - 5 * MINUTE,
        )
        errors = detection(onset_at=END - MINUTE, ended_at=END + 5 * MINUTE)
        assert first_degrading([errors, follower, slow]) is slow
        incident, _ = grouped(errors, follower, slow)
        kinds = [entry.kind for entry in incident.timeline]
        assert kinds == [
            EntryKind.FIRST_DEGRADATION, EntryKind.DEGRADATION, EntryKind.DETECTION, EntryKind.RECOVERY,
        ]  # fmt: skip
        assert incident.timeline[0].title == "GET /route-1 was the first endpoint to degrade"
        assert incident.timeline[1].title == "GET /route-2 followed after 4 min"
        assert incident.first_degraded_endpoint_id == 1
        assert incident.title.endswith("and 2 more")
        assert incident.started_at == slow.onset_at

    def minute(self, offset: int, errors: int, requests: int = 40) -> EndpointMinute:
        return EndpointMinute(END - offset * MINUTE, requests, errors, 0, 50, 90)

    def test_onset_is_found_by_walking_back(self) -> None:
        minutes = [self.minute(n, 20 if n <= 6 and n != 3 else 0) for n in range(1, 15)]
        assert find_onset(minutes, "ratio_5xx_5m", 0.0, 0.5) == END - 6 * MINUTE

    def test_two_good_minutes_end_the_walk(self) -> None:
        minutes = [self.minute(n, 0 if n in {3, 4} else 20) for n in range(1, 15)]
        assert find_onset(minutes, "ratio_5xx_5m", 0.0, 0.5) == END - 2 * MINUTE

    def test_quiet_minutes_are_skipped(self) -> None:
        minutes = [self.minute(1, 20), self.minute(2, 0, requests=2), self.minute(3, 20)]
        assert find_onset(minutes, "ratio_5xx_5m", 0.0, 0.5) == END - 3 * MINUTE

    def test_traffic_before_the_degradation(self) -> None:
        usual = {END - n * MINUTE: 40 for n in range(-1, 25)}
        change = preceding_traffic_change(usual, base(200, 5), END)
        assert change is None
        assert traffic_entry(change, END).title.startswith("No notable change")
        busy = {moment: 400 if moment >= END - 8 * MINUTE else count for moment, count in usual.items()}
        change = preceding_traffic_change(busy, base(200, 5), END)
        assert change is not None
        assert traffic_entry(change, END).title == "Traffic rose before the degradation"
