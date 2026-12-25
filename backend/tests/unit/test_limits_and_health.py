"""Arithmetic of rate limits and of the health score."""

from __future__ import annotations

import math
from datetime import timedelta

import pytest

from app.core.schemas import Severity
from app.metrics import health
from app.recommendations.arithmetic import (
    CLIENT_NEEDS,
    ENDPOINT_NEEDS,
    from_histogram,
    from_rates,
    limit_for,
    nice,
)
from app.recommendations.explain import template

from .builders import END, histogram


class TestLimits:
    @pytest.mark.parametrize(
        ("p995", "limit", "burst"),
        [(42, 70, 18), (0, 10, 5), (60, 90, 23), (100, 150, 38), (700, 1100, 275), (8000, 12_000, 3000)],
    )
    def test_headroom_and_rounding(self, p995: float, limit: int, burst: int) -> None:
        assert limit_for(p995) == (limit, burst)

    def test_products_are_not_rounded_up_a_step_too_far(self) -> None:
        assert [nice(value) for value in (63, 70, 101, 1001)] == [70, 70, 150, 1100]
        assert limit_for(40 / 1.5)[0] == 40

    def test_from_rates(self) -> None:
        result = from_rates([(10, 199), (300, 1)])
        assert result.p50_per_minute == 10
        assert result.max_per_minute == 300
        assert result.affected_client_minutes == 1
        assert from_rates([(20, 500)]).affected_client_minutes == 0

    def test_from_histogram(self) -> None:
        result = from_histogram(histogram(20, 1000), 20)
        assert result.limit_per_minute == 30
        assert result.affected_client_minutes == 0

    def test_confidence_needs_days_and_samples(self) -> None:
        assert ENDPOINT_NEEDS.confidence(5000, 7) == "HIGH"
        assert ENDPOINT_NEEDS.confidence(5000, 6) == "MEDIUM"
        assert ENDPOINT_NEEDS.confidence(999, 10) == "LOW"
        assert not ENDPOINT_NEEDS.met(500, 4, 1)
        assert CLIENT_NEEDS.met(200, 1, 1)
        assert not CLIENT_NEEDS.met(199, 1, 1)

    @pytest.mark.parametrize(
        ("affected", "ending"), [(0, "no observed minutes"), (1, "1 observed minute above")]
    )
    def test_explanation(self, affected: int, ending: str) -> None:
        item = {
            "days_covered": 1, "distinct_clients": 8, "subject_kind": "ENDPOINT", "client_minutes": 900,
            "affected_client_minutes": affected, "p995_per_minute": 42.0, "headroom": 1.5,
            "limit_per_minute": 70,
        }  # fmt: skip
        text = template(item)
        assert "over 1 day, 8 clients sent at most 42 requests a minute" in text
        assert ending in text


def windows(requests: int = 100, errors: int = 0, latency: float = 100) -> list[health.EndpointWindow]:
    hist = histogram(latency, requests)
    return [health.EndpointWindow(1, "GET", "/a", requests, errors, hist, latency, math.log(100))]


class TestHealth:
    def test_healthy(self) -> None:
        summary, _, parts = health.summarise("OK", windows(), None)
        assert (summary.score, summary.label) == (100, "HEALTHY")
        assert (parts.errors, parts.latency, parts.incident) == (0, 0, 0)

    def test_penalties_add_up(self) -> None:
        summary, _, parts = health.summarise("OK", windows(errors=5, latency=250), Severity.HIGH)
        assert parts.errors == 25
        assert parts.incident == 15
        assert 0 < parts.latency < 30
        assert summary.score == round(60 - parts.latency)
        assert summary.label == "UNHEALTHY"

    def test_worst_case_is_zero(self) -> None:
        summary, _, _ = health.summarise("OK", windows(errors=100, latency=5000), Severity.CRITICAL)
        assert summary.score == 0

    @pytest.mark.parametrize(("score", "label"), [(90, "HEALTHY"), (89, "DEGRADED"), (69, "UNHEALTHY")])
    def test_labels(self, score: int, label: str) -> None:
        assert health.label_of(score) == label

    def test_no_score_without_data(self) -> None:
        assert health.service_state(None, None, END) == "WAITING_FOR_DATA"
        assert health.service_state(END, END, END + timedelta(minutes=11)) == "NO_RECENT_DATA"
        assert health.service_state(END, END, END + timedelta(minutes=10)) == "OK"
        summary, latency, _ = health.summarise("NO_RECENT_DATA", [], None)
        assert (summary.score, summary.label, latency.p95_ms) == (None, None, None)
