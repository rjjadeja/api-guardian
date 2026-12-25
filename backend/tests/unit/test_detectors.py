"""Every rule with a case that fires and cases that stay silent."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import timedelta

import pytest

from app.core.schemas import Severity
from app.detection.registry import DETECTORS, run_detectors
from app.detection.types import (
    Candidate,
    DetectionType,
    Detector,
    RollupWindow,
    ServiceContext,
    SubjectKind,
)
from app.detection.wording import REVIEW, is_neutral

from ..contract import evidence_columns
from .builders import END, Scores, actor, base, context, endpoint, owners, route, traffic, window

D = DetectionType
RATE = "requests_5m"


def run(type_: DetectionType, service: ServiceContext, data: RollupWindow) -> list[Candidate]:
    detectors: Sequence[Detector] = [d for d in DETECTORS if d.type is type_]
    found = run_detectors(service, data, detectors)
    assert all(c.type is type_ and c.title.endswith(REVIEW) and is_neutral(c.title) for c in found)
    assert all(set(row) == evidence_columns(type_) for c in found for row in c.rows)
    return found


def twice(**values: float) -> RollupWindow:
    return window([traffic(**values)], [traffic(**values)])  # type: ignore[arg-type]


class TestTrafficSpike:
    service = context({("service", RATE): base(200, 10), ("endpoint 1", RATE): base(200, 10)})

    def test_fires_for_the_service_once(self) -> None:
        found = run(D.TRAFFIC_SPIKE, self.service, twice(requests=600))
        assert [(c.subject_kind, c.severity, c.observed) for c in found] == [
            (SubjectKind.SERVICE, Severity.LOW, 600)
        ]

    def test_five_times_the_usual_is_medium(self) -> None:
        assert run(D.TRAFFIC_SPIKE, self.service, twice(requests=1000))[0].severity is Severity.MEDIUM

    def test_a_single_window_is_not_enough(self) -> None:
        data = window([traffic(requests=600)], [traffic(requests=210)])
        assert run(D.TRAFFIC_SPIKE, self.service, data) == []

    def test_less_than_double_is_ignored(self) -> None:
        assert run(D.TRAFFIC_SPIKE, self.service, twice(requests=390)) == []

    def test_small_numbers_are_ignored(self) -> None:
        service = context({("service", RATE): base(5)})
        assert run(D.TRAFFIC_SPIKE, service, twice(requests=99)) == []

    def test_hourly_job_is_usual_although_the_median_does_not_show_it(self) -> None:
        service = context({("service", RATE): base(200, 10, 560)})
        assert run(D.TRAFFIC_SPIKE, service, twice(requests=600)) == []
        found = run(D.TRAFFIC_SPIKE, service, twice(requests=800))
        assert [c.expected_high for c in found] == [700]

    def test_endpoint_is_reported_when_the_service_is_normal(self) -> None:
        service = context({("service", RATE): base(5000, 100), ("endpoint 1", RATE): base(100, 5)})
        found = run(D.TRAFFIC_SPIKE, service, twice(requests=700))
        assert [(c.subject_kind, c.endpoint_id) for c in found] == [(SubjectKind.ENDPOINT, 1)]

    def test_at_most_three_endpoints(self) -> None:
        service = context({(f"endpoint {n}", RATE): base(100, 5) for n in range(6)})
        group = [traffic(n, 700 + n) for n in range(6)]
        assert len(run(D.TRAFFIC_SPIKE, service, window(group, group))) == 3

    def test_without_a_baseline_nothing_fires(self) -> None:
        assert run(D.TRAFFIC_SPIKE, context(), twice(requests=9000)) == []


class TestTrafficDrop:
    service = context({("service", RATE): base(500, 20)})

    @pytest.mark.parametrize(("requests", "severity"), [(200, Severity.MEDIUM), (0, Severity.HIGH)])
    def test_fires(self, requests: int, severity: Severity) -> None:
        found = run(D.TRAFFIC_DROP, self.service, twice(requests=requests))
        assert [c.severity for c in found] == [severity]

    def test_not_while_the_platform_itself_was_down(self) -> None:
        group = [traffic(requests=0)]
        assert run(D.TRAFFIC_DROP, self.service, window(group, group, covered_minutes=9)) == []

    def test_half_of_the_traffic_is_not_a_drop(self) -> None:
        assert run(D.TRAFFIC_DROP, self.service, twice(requests=260)) == []

    def test_quiet_services_are_ignored(self) -> None:
        service = context({("service", RATE): base(49)})
        assert run(D.TRAFFIC_DROP, service, twice(requests=0)) == []

    def test_at_night_only_a_near_total_loss_counts(self) -> None:
        service = context({("service", RATE): base(60)})
        assert run(D.TRAFFIC_DROP, service, twice(requests=15)) == []
        assert [c.severity for c in run(D.TRAFFIC_DROP, service, twice(requests=2))] == [Severity.HIGH]

    def test_silent_endpoint_is_found_although_it_has_no_rows(self) -> None:
        service = context(
            {("service", RATE): base(1000, 50), ("endpoint 1", RATE): base(200, 8)}, endpoint(1), endpoint(2)
        )
        group = [traffic(2, 900)]
        assert [c.endpoint_id for c in run(D.TRAFFIC_DROP, service, window(group, group))] == [1]


class TestErrorSpike:
    service = context(
        {("endpoint 1", "ratio_5xx_5m"): base(0.01), ("endpoint 1", "ratio_4xx_5m"): base(0.02)}
    )

    @pytest.mark.parametrize(
        ("errors", "severity"),
        [(24, Severity.MEDIUM), (60, Severity.HIGH), (120, Severity.CRITICAL)],
    )
    def test_server_errors_need_one_window(self, errors: int, severity: Severity) -> None:
        data = window([traffic(count_5xx=errors)], [traffic()])
        found = run(D.ERROR_SPIKE, self.service, data)
        assert [(c.variant, c.severity) for c in found] == [("5xx", severity)]

    def test_client_errors_need_two_windows(self) -> None:
        bad = [traffic(count_4xx=80, count_404=80)]
        assert run(D.ERROR_SPIKE, self.service, window(bad, [traffic()])) == []
        found = run(D.ERROR_SPIKE, self.service, window(bad, bad))
        assert [(c.variant, c.severity) for c in found] == [("4xx", Severity.LOW)]

    def test_authentication_errors_belong_to_another_rule(self) -> None:
        bad = [traffic(count_4xx=90, count_401=50, count_403=40)]
        assert run(D.ERROR_SPIKE, self.service, window(bad, bad)) == []

    def test_few_requests_are_ignored(self) -> None:
        assert run(D.ERROR_SPIKE, self.service, window([traffic(requests=19, count_5xx=19)], [])) == []

    def test_few_errors_are_ignored(self) -> None:
        assert run(D.ERROR_SPIKE, self.service, window([traffic(requests=20, count_5xx=4)], [])) == []

    def test_an_endpoint_that_often_fails_needs_more(self) -> None:
        service = context({("endpoint 1", "ratio_5xx_5m"): base(0.10, 0.03)})
        assert run(D.ERROR_SPIKE, service, window([traffic(count_5xx=60)], [])) == []

    def test_sensitive_endpoint_raises_the_severity(self) -> None:
        service = context({("endpoint 1", "ratio_5xx_5m"): base(0.01)}, endpoint(is_sensitive=True))
        assert run(D.ERROR_SPIKE, service, window([traffic(count_5xx=24)], []))[0].severity is Severity.HIGH


class TestLatencyDrift:
    service = context({("endpoint 1", "ln_p95_5m"): base(math.log(100), 0.05)})

    @pytest.mark.parametrize(
        ("latency", "severity"), [(200, Severity.LOW), (300, Severity.MEDIUM), (700, Severity.HIGH)]
    )
    def test_fires(self, latency: float, severity: Severity) -> None:
        found = run(D.LATENCY_DRIFT, self.service, twice(latency=latency))
        assert [(c.metric, c.severity) for c in found] == [("p95_5m", severity)]

    def test_a_single_slow_window_is_not_enough(self) -> None:
        data = window([traffic(latency=700)], [traffic(latency=100)])
        assert run(D.LATENCY_DRIFT, self.service, data) == []

    def test_few_requests_are_ignored(self) -> None:
        assert run(D.LATENCY_DRIFT, self.service, twice(latency=700, requests=29)) == []

    def test_a_few_milliseconds_do_not_matter(self) -> None:
        service = context({("endpoint 1", "ln_p95_5m"): base(math.log(5))})
        assert run(D.LATENCY_DRIFT, service, twice(latency=40)) == []

    def test_p99_is_used_when_p95_is_normal(self) -> None:
        service = context(
            {
                ("endpoint 1", "ln_p95_5m"): base(math.log(690)),
                ("endpoint 1", "ln_p99_5m"): base(math.log(100)),
            }
        )
        assert [c.metric for c in run(D.LATENCY_DRIFT, service, twice(latency=700))] == ["p99_5m"]


class TestAuthFailureBurst:
    def test_client(self) -> None:
        data = window(actors=[[actor(request_count=50, auth_failure_count=40)]])
        found = run(D.AUTH_FAILURE_BURST, context(), data)
        assert [(c.subject_key, c.severity) for c in found] == [("client-1", Severity.MEDIUM)]

    def test_many_failures_are_high(self) -> None:
        data = window(
            actors=[[actor("203.0.113.9", SubjectKind.IP, request_count=100, auth_failure_count=100)]]
        )
        found = run(D.AUTH_FAILURE_BURST, context(), data)
        assert [(c.subject_kind, c.severity) for c in found] == [(SubjectKind.IP, Severity.HIGH)]

    def test_mostly_successful_client_is_ignored(self) -> None:
        # The address row holds only the failures of clients that are known by a key.
        address = actor("203.0.113.9", SubjectKind.IP, request_count=40, auth_failure_count=40)
        data = window(actors=[[actor(request_count=100, auth_failure_count=40), address]])
        assert run(D.AUTH_FAILURE_BURST, context(), data) == []

    def test_known_expired_key_is_ignored_together_with_its_address(self) -> None:
        service = context({("client-1", "auth_failures_5m"): base(35, 3)})
        failing = [
            actor(request_count=40, auth_failure_count=40),
            actor("203.0.113.9", SubjectKind.IP, request_count=40, auth_failure_count=40),
        ]
        assert run(D.AUTH_FAILURE_BURST, service, window(actors=[failing])) == []

    def test_address_of_a_reported_client_is_not_reported_again(self) -> None:
        failing = [
            actor(request_count=40, auth_failure_count=40),
            actor("203.0.113.9", SubjectKind.IP, request_count=42, auth_failure_count=42),
        ]
        found = run(D.AUTH_FAILURE_BURST, context(), window(actors=[failing]))
        assert [c.subject_kind for c in found] == [SubjectKind.CLIENT]


class TestDestructiveBurst:
    service = context(
        {("peers", "deletes_5m"): base(0, 0, 3, 1.5), ("peers", "writes_5m"): base(4, 2, 15, 1.5)}
    )

    def test_deletions(self) -> None:
        data = window(actors=[[actor(request_count=60, write_count=60, delete_count=60)]])
        found = run(D.DESTRUCTIVE_BURST, self.service, data)
        assert [(c.variant, c.severity) for c in found] == [("delete", Severity.HIGH)]

    def test_sensitive_deletions_need_half_and_are_critical(self) -> None:
        data = window(
            actors=[[actor(request_count=16, write_count=16, delete_count=16, sensitive_delete_count=16)]]
        )
        found = run(D.DESTRUCTIVE_BURST, self.service, data)
        assert [(c.variant, c.severity) for c in found] == [("delete", Severity.CRITICAL)]

    def test_writes(self) -> None:
        data = window(actors=[[actor(request_count=200, write_count=200)]])
        found = run(D.DESTRUCTIVE_BURST, self.service, data)
        assert [(c.variant, c.severity) for c in found] == [("write", Severity.MEDIUM)]

    def test_refused_requests_have_changed_nothing(self) -> None:
        counts = {"request_count": 200, "write_count": 200, "delete_count": 60}
        refused = window(actors=[[actor(auth_failure_count=195, **counts)]])
        assert run(D.DESTRUCTIVE_BURST, self.service, refused) == []
        # Failures do not hide the deletions that were accepted.
        mixed = window(actors=[[actor(auth_failure_count=140, **counts)]])
        assert [c.observed for c in run(D.DESTRUCTIVE_BURST, self.service, mixed)] == [60]

    def test_few_deletions_are_ignored(self) -> None:
        data = window(actors=[[actor(request_count=29, write_count=29, delete_count=29)]])
        assert run(D.DESTRUCTIVE_BURST, self.service, data) == []

    def test_client_that_always_deletes_is_ignored(self) -> None:
        service = context({("client-1", "deletes_5m"): base(50, 5, 70, 1.5)})
        data = window(actors=[[actor(request_count=60, write_count=60, delete_count=60)]])
        assert run(D.DESTRUCTIVE_BURST, service, data) == []


class TestCrossTenantAccess:
    service = context({("peers", "owners_15m"): base(1, 0, 2, 1.5)})

    @pytest.mark.parametrize(("success", "severity"), [(90, Severity.HIGH), (10, Severity.MEDIUM)])
    def test_fires(self, success: int, severity: Severity) -> None:
        found = run(D.CROSS_TENANT_ACCESS, self.service, window(clients_15m=[owners(20, success=success)]))
        assert [c.severity for c in found] == [severity]

    def test_few_owners(self) -> None:
        assert run(D.CROSS_TENANT_ACCESS, self.service, window(clients_15m=[owners(14)])) == []

    def test_support_client_with_many_owners_every_day(self) -> None:
        service = context({("client-1", "owners_15m"): base(40, 5, 60, 1.5)})
        assert run(D.CROSS_TENANT_ACCESS, service, window(clients_15m=[owners(100)])) == []

    def test_without_history_nothing_fires(self) -> None:
        assert run(D.CROSS_TENANT_ACCESS, context(), window(clients_15m=[owners(500)])) == []


class TestEnumeration:
    def test_sequential_and_missing_is_high(self) -> None:
        data = window(routes_5m=[route(80, seq_true=70, seq_evaluated=80, not_found_count=40)])
        assert [c.severity for c in run(D.ENUMERATION, context(), data)] == [Severity.HIGH]

    @pytest.mark.parametrize("values", [{"seq_true": 70, "seq_evaluated": 80}, {"not_found_count": 40}])
    def test_one_sign_is_medium(self, values: dict[str, int]) -> None:
        found = run(D.ENUMERATION, context(), window(routes_5m=[route(80, **values)]))
        assert [c.severity for c in found] == [Severity.MEDIUM]

    def test_many_records_without_a_sign_are_normal(self) -> None:
        assert run(D.ENUMERATION, context(), window(routes_5m=[route(200, seq_evaluated=200)])) == []

    def test_few_records(self) -> None:
        data = window(routes_5m=[route(59, seq_true=59, seq_evaluated=59)])
        assert run(D.ENUMERATION, context(), data) == []

    def test_nightly_export_of_a_known_client(self) -> None:
        service = context({("client-1", "resources_5m"): base(90, 10, 120, 1.5)})
        data = window(routes_5m=[route(130, seq_true=130, seq_evaluated=130)])
        assert run(D.ENUMERATION, service, data) == []

    def test_one_detection_per_client(self) -> None:
        many = [route(n, endpoint_id=n, seq_true=n, seq_evaluated=n) for n in (70, 90)]
        assert [c.endpoint_id for c in run(D.ENUMERATION, context(), window(routes_5m=many))] == [90]


class TestUnauthenticatedSuccess:
    data = window(endpoints_15m=[traffic(unauth_success_count=6)])

    def test_endpoint_that_requires_credentials(self) -> None:
        service = context({}, endpoint(auth_expectation="REQUIRED"))
        assert [c.severity for c in run(D.UNAUTHENTICATED_SUCCESS, service, self.data)] == [Severity.HIGH]

    def test_new_endpoint_without_expectation(self) -> None:
        service = context({}, endpoint(first_seen_at=END - timedelta(hours=1)))
        assert [c.severity for c in run(D.UNAUTHENTICATED_SUCCESS, service, self.data)] == [Severity.MEDIUM]

    @pytest.mark.parametrize(
        "values",
        [
            {"auth_expectation": "OPEN"},
            {"auth_expectation": "UNKNOWN"},
            {"auth_expectation": "REQUIRED", "is_public": True},
        ],
    )
    def test_endpoints_that_may_be_open(self, values: dict[str, object]) -> None:
        assert run(D.UNAUTHENTICATED_SUCCESS, context({}, endpoint(**values)), self.data) == []

    def test_single_requests(self) -> None:
        service = context({}, endpoint(auth_expectation="REQUIRED"))
        data = window(endpoints_15m=[traffic(unauth_success_count=4)])
        assert run(D.UNAUTHENTICATED_SUCCESS, service, data) == []


class TestNewEndpoint:
    recent = END - timedelta(minutes=10)

    @pytest.mark.parametrize(("method", "severity"), [("GET", Severity.LOW), ("DELETE", Severity.MEDIUM)])
    def test_fires(self, method: str, severity: Severity) -> None:
        service = context({}, endpoint(method=method, first_seen_at=self.recent))
        found = run(D.NEW_ENDPOINT, service, window(endpoints_15m=[traffic(requests=5)]))
        assert [c.severity for c in found] == [severity]

    @pytest.mark.parametrize(
        "values",
        [
            {"is_documented": True},
            {"path": "__unmatched__"},
            {"path": "__other__"},
            {"first_seen_at": END - timedelta(hours=25)},
        ],
    )
    def test_known_endpoints(self, values: dict[str, object]) -> None:
        service = context({}, endpoint(**{"first_seen_at": self.recent, **values}))  # type: ignore[arg-type]
        assert run(D.NEW_ENDPOINT, service, window(endpoints_15m=[traffic(requests=5)])) == []

    def test_probes_that_find_nothing(self) -> None:
        service = context({}, endpoint(first_seen_at=self.recent))
        data = window(endpoints_15m=[traffic(requests=50, count_4xx=48, count_404=48)])
        assert run(D.NEW_ENDPOINT, service, data) == []

    def test_silent_while_learning(self) -> None:
        service = context({}, endpoint(first_seen_at=self.recent), learning_completed_at=None)
        assert run(D.NEW_ENDPOINT, service, window(endpoints_15m=[traffic(requests=50)])) == []


class TestQuietEndpoint:
    def resumed(self, days: float, **values: object) -> ServiceContext:
        moment = END - timedelta(minutes=2)
        return context({}, endpoint(quiet_since=moment - timedelta(days=days), resumed_at=moment, **values))

    def test_fires(self) -> None:
        found = run(D.QUIET_ENDPOINT, self.resumed(9), window(active_days={1: 9}))
        assert [(c.severity, c.observed) for c in found] == [(Severity.LOW, 9)]

    def test_sensitive_endpoint(self) -> None:
        found = run(D.QUIET_ENDPOINT, self.resumed(9, is_sensitive=True), window(active_days={1: 9}))
        assert [c.severity for c in found] == [Severity.MEDIUM]

    def test_short_gap(self) -> None:
        assert run(D.QUIET_ENDPOINT, self.resumed(6), window(active_days={1: 6})) == []

    def test_whole_service_was_silent(self) -> None:
        assert run(D.QUIET_ENDPOINT, self.resumed(9), window(active_days={1: 2})) == []

    def test_silent_while_learning(self) -> None:
        moment = END - timedelta(minutes=2)
        service = context(
            {},
            endpoint(quiet_since=moment - timedelta(days=9), resumed_at=moment),
            learning_completed_at=None,
        )
        assert run(D.QUIET_ENDPOINT, service, window(active_days={1: 9})) == []


class TestBehaviouralOutlier:
    odd = actor(request_count=60, error_count=30)
    before = actor(request_count=55, error_count=30)

    @pytest.mark.parametrize(("score", "severity"), [(1.2, Severity.LOW), (1.3, Severity.MEDIUM)])
    def test_fires_after_two_windows(self, score: float, severity: Severity) -> None:
        service = context(model=Scores({self.odd: score, self.before: 1.2}))
        found = run(D.BEHAVIOURAL_OUTLIER, service, window(actors=[[self.odd], [self.before]]))
        assert [c.severity for c in found] == [severity]
        assert found[0].rows[0]["feature"] == "error_ratio"

    def test_one_window_is_not_enough(self) -> None:
        service = context(model=Scores({self.odd: 1.3, self.before: 0.9}))
        assert run(D.BEHAVIOURAL_OUTLIER, service, window(actors=[[self.odd], [self.before]])) == []
        assert run(D.BEHAVIOURAL_OUTLIER, service, window(actors=[[self.odd], []])) == []

    def test_without_a_model(self) -> None:
        assert run(D.BEHAVIOURAL_OUTLIER, context(), window(actors=[[self.odd], [self.before]])) == []

    def test_explained_by_a_rule(self) -> None:
        burst = actor(request_count=60, write_count=60, delete_count=60)
        service = context({("peers", "deletes_5m"): base(0, 0, 3, 1.5)}, model=Scores({burst: 1.3}))
        found = run_detectors(service, window(actors=[[burst], [burst]]))
        assert [c.type for c in found] == [D.DESTRUCTIVE_BURST]
        assert found[0].rows[-1]["feature"] == "error_ratio"


def test_higher_threshold_silences_a_detector() -> None:
    data = window(actors=[[actor(request_count=40, auth_failure_count=40)]])
    assert run(D.AUTH_FAILURE_BURST, context(thresholds={D.AUTH_FAILURE_BURST: 60}), data) == []


def test_a_failing_detector_does_not_stop_the_others(caplog: pytest.LogCaptureFixture) -> None:
    class Broken:
        type = D.TRAFFIC_SPIKE

        def run(self, service: ServiceContext, data: RollupWindow) -> list[Candidate]:
            raise ZeroDivisionError

    burst = next(d for d in DETECTORS if d.type is D.AUTH_FAILURE_BURST)
    data = window(actors=[[actor(request_count=40, auth_failure_count=40)]])
    assert len(run_detectors(context(), data, [Broken(), burst])) == 1  # type: ignore[list-item]
    assert "detector failed" in caplog.text
