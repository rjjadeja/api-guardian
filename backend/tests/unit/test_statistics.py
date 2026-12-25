"""Scores, histograms, baselines, thresholds and the outlier model."""

from __future__ import annotations

import math
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from app.detection import baseline as b
from app.detection.defaults import THRESHOLDS
from app.detection.histogram import BUCKETS, bucket_index, merge, quantile
from app.detection.outlier_model import (
    COUNT_FIELDS,
    InvalidModelError,
    ModelScorer,
    TrainingData,
    dump,
    load_estimator,
    train,
)
from app.detection.thresholds import effective_threshold
from app.detection.types import DetectionType, Scope
from app.detection.zscore import LIMIT, robust_z, sigma_count, sigma_log, sigma_ratio

from .builders import actor, histogram

MONDAY = int(datetime(2026, 1, 5, tzinfo=UTC).timestamp()) // 60


class TestScores:
    def test_steady_baseline_does_not_divide_by_zero(self) -> None:
        assert sigma_count(0, 0) == 1
        assert sigma_count(100, 0) == 10
        assert sigma_ratio(0, 0, 100) == pytest.approx(0.01)
        assert sigma_log(0, 10_000) == 0.05

    def test_spread_of_the_data_wins_when_it_is_larger(self) -> None:
        assert sigma_count(100, 20) == pytest.approx(29.652)
        assert sigma_ratio(0.2, 0.1, 10_000) == pytest.approx(0.14826)

    def test_few_requests_widen_a_ratio(self) -> None:
        assert sigma_ratio(0.5, 0, 25) == pytest.approx(0.1)

    def test_score_is_limited(self) -> None:
        assert robust_z(130, 100, 10) == 3
        assert robust_z(1e9, 0, 1) == LIMIT
        assert robust_z(-1e9, 0, 1) == -LIMIT


class TestHistogram:
    def test_edges(self) -> None:
        assert bucket_index(0) == bucket_index(1) == 0
        assert bucket_index(2) == 4
        assert bucket_index(1e12) == BUCKETS - 1

    def test_quantiles_of_known_values(self) -> None:
        values = np.random.default_rng(1).lognormal(4, 0.6, 20_000)
        counts = [0] * BUCKETS
        for value in values:
            counts[bucket_index(value)] += 1
        for q in (0.5, 0.95, 0.99):
            estimate = quantile(counts, q, float(values.max()))
            assert estimate == pytest.approx(np.quantile(values, q), rel=0.05)

    def test_empty_and_maximum(self) -> None:
        assert quantile([0] * BUCKETS, 0.95, 0) is None
        assert quantile(histogram(100, 10), 0.99, 92) == 92

    def test_merge(self) -> None:
        assert sum(merge([histogram(10, 3), histogram(500, 4)])) == 7

    def test_vectorised_form_gives_the_same(self) -> None:
        rng = np.random.default_rng(2)
        counts = rng.integers(0, 4, (50, BUCKETS))
        counts[:, 5] += 1
        maximum = rng.uniform(1, 70_000, 50)
        for q in (0.5, 0.95, 0.99):
            expected = [quantile(row, q, top) for row, top in zip(counts.tolist(), maximum, strict=True)]
            assert b.histogram_quantiles(counts, maximum, q) == pytest.approx(expected)


class TestBaseline:
    def test_slots(self) -> None:
        starts = np.array([MONDAY, MONDAY + 61, MONDAY + 7 * 1440 - 5])
        assert b.weekly_slot(starts).tolist() == [0, 1, 167]

    def test_only_complete_and_undisturbed_buckets_count(self) -> None:
        covered = [m for m in range(100, 120) if m != 107]
        assert b.usable_buckets(covered, [], 200, 5) == [100, 110, 115]
        assert b.usable_buckets(covered, [(112, 114)], 200, 5) == [100, 115]
        assert b.usable_buckets(covered, [], 119, 5) == [100, 110]

    def test_every_hour_contributes_to_the_sample_of_all(self) -> None:
        starts = np.arange(MONDAY, MONDAY + 14 * 1440, 5)
        chosen = starts[b.is_sampled(starts)]
        assert len(chosen) == pytest.approx(len(starts) / 6, rel=0.02)
        assert set((chosen % 60).tolist()) == set(range(0, 60, 5))

    def test_service_median_and_spread(self) -> None:
        starts = np.arange(MONDAY, MONDAY + 60, 5)
        row = b.service_baseline(starts, np.arange(12) * 10, MONDAY, Scope.HOUR_OF_WEEK, 0)
        assert row is not None
        assert (row.median, row.mad, row.sample_count) == (55, 30, 12)
        assert b.service_baseline(starts, np.arange(12), MONDAY, Scope.HOUR_OF_WEEK, 5) is None

    def rows(self) -> list[b.BaselineRow]:
        def row(scope: Scope, slot: int, samples: int, median: float) -> b.BaselineRow:
            return b.BaselineRow("SERVICE", "", "requests_5m", scope, slot, samples, median, 1, median)

        return [
            row(Scope.HOUR_OF_WEEK, 12, 11, 1),
            row(Scope.HOUR_OF_WEEK, 13, 12, 2),
            row(Scope.HOUR_OF_DAY, 12, 36, 3),
            row(Scope.ALL, 0, 72, 4),
        ]

    @pytest.mark.parametrize(("hour", "median", "factor"), [(13, 2, 1.0), (12, 3, 1.25), (15, 4, 1.5)])
    def test_fallback_to_a_wider_scope(self, hour: int, median: float, factor: float) -> None:
        table = b.BaselineTable(self.rows(), datetime(2026, 1, 5, hour, 30, tzinfo=UTC))
        found = table.service("requests_5m")
        assert found is not None
        assert (found.median, found.k) == (median, factor)
        assert table.endpoint(1, "requests_5m") is None

    def test_client_needs_a_history(self) -> None:
        values = np.concatenate([np.full(12, 5.0), np.full(11, 9.0)])
        buckets = b.ClientBuckets(["a", "b"], np.repeat([0, 1], [12, 11]), {"deletes_5m": values})
        rows = {(r.subject_kind, r.subject_key): r for r in b.client_baselines(buckets)}
        assert set(rows) == {("PEERS", ""), ("CLIENT", "a")}
        assert rows["PEERS", ""].sample_count == 23

    @pytest.mark.parametrize(
        ("with_key", "without", "expected"),
        [(100, 0, "REQUIRED"), (19, 0, "UNKNOWN"), (50, 50, "OPEN"), (0, 25, "OPEN"), (3, 3, "UNKNOWN")],
    )
    def test_auth_expectation(self, with_key: int, without: int, expected: str) -> None:
        assert b.classify_auth(with_key, without) == expected


class TestThresholds:
    def test_feedback_raises_within_the_limit(self) -> None:
        kind = DetectionType.TRAFFIC_SPIKE
        assert effective_threshold(kind, None, 0) == 6
        assert effective_threshold(kind, None, 1) == 7.5
        assert effective_threshold(kind, None, 50) == 18
        assert effective_threshold(kind, 4, 1) == 5
        assert effective_threshold(kind, 0.1, 0) == 3

    def test_outlier_threshold_moves_in_small_steps(self) -> None:
        assert effective_threshold(DetectionType.BEHAVIOURAL_OUTLIER, None, 1) == pytest.approx(1.2075)

    def test_defaults_are_inside_their_limits(self) -> None:
        assert set(THRESHOLDS) == set(DetectionType)
        assert all(t.minimum <= t.default <= t.maximum for t in THRESHOLDS.values())


def training(rows: int = 1200, clients: int = 10) -> TrainingData:
    rng = np.random.default_rng(3)
    counts = {name: np.zeros(rows) for name in COUNT_FIELDS}
    counts["request_count"] = rng.poisson(60, rows) + 10.0
    counts["distinct_endpoints"] = rng.integers(3, 6, rows).astype(float)
    counts["write_count"] = rng.binomial(20, 0.3, rows).astype(float)
    counts["distinct_owners"] = 1.0 + rng.binomial(2, 0.1, rows)
    # A forest can only split features that vary in the training data.
    for name in ("error_count", "auth_failure_count", "delete_count"):
        counts[name] = rng.binomial(3, 0.1, rows).astype(float)
    return TrainingData(np.arange(rows) % clients, np.arange(rows) * 5, counts)


class TestOutlierModel:
    usual = actor(request_count=70, distinct_endpoints=4, write_count=6, distinct_owners=1)
    odd = actor("odd", request_count=70, distinct_endpoints=9, error_count=40, auth_failure_count=20,
                write_count=60, delete_count=30, distinct_owners=30)  # fmt: skip

    def test_scores_and_explanation(self) -> None:
        model = train(training())
        assert model is not None
        scorer = ModelScorer(model)
        usual, odd = scorer.score([self.usual, self.odd])
        assert usual < 0.8
        assert odd > 1
        assert scorer.score([self.odd]) == [odd]
        assert abs(scorer.explain(self.odd)[0].z) > 5
        assert len(scorer.explain(self.odd)) == 3

    def test_training_is_repeatable(self) -> None:
        first, second = train(training()), train(training())
        assert first is not None
        assert second is not None
        assert ModelScorer(first).score([self.odd]) == ModelScorer(second).score([self.odd])

    @pytest.mark.parametrize(("rows", "clients"), [(499, 10), (1200, 4), (250, 10)])
    def test_too_little_data(self, rows: int, clients: int) -> None:
        assert train(training(rows, clients)) is None

    def test_a_changed_model_is_not_loaded(self) -> None:
        model = train(training())
        assert model is not None
        payload, signature = dump(model, "k" * 32)
        loaded = load_estimator(payload, signature, "k" * 32)
        assert len(loaded.estimators_) == 100
        with pytest.raises(InvalidModelError):
            load_estimator(payload + b"x", signature, "k" * 32)
        with pytest.raises(InvalidModelError):
            load_estimator(payload, signature, "other" * 8)


def test_the_api_does_not_load_the_training_library() -> None:
    code = "import sys, app.main; print([m for m in ('sklearn', 'pandas', 'scipy') if m in sys.modules])"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True
    )
    assert result.stdout.strip() == "[]"


def test_ln_scale_is_used_for_latency() -> None:
    row = b.histogram_quantiles(np.array([histogram(100, 50)]), np.array([100.0]), 0.95)
    assert math.log(row[0]) == pytest.approx(math.log(100), abs=0.2)
    assert timedelta(minutes=b.BUCKET_MINUTES) == timedelta(minutes=5)
