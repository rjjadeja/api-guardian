"""Isolation Forest over the behaviour of clients. Only the worker and the evaluation import this."""

from __future__ import annotations

import gzip
import hmac
import pickle
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
import sklearn
from numpy.typing import NDArray
from sklearn.ensemble import IsolationForest

from app.core.security import sign
from app.detection.types import ActorWindow, FeatureDeviation
from app.detection.zscore import MAD_TO_SIGMA, robust_z

type Matrix = NDArray[np.float64]

FEATURES = (
    "request_rate",
    "error_ratio",
    "auth_failure_ratio",
    "distinct_endpoints",
    "write_ratio",
    "delete_ratio",
    "distinct_owners",
    "sequential_score",
)
LIBRARY_VERSION: str = sklearn.__version__
MIN_ROWS = 500
MIN_CLIENTS = 5
MIN_SPAN_MINUTES = 24 * 60
MAX_ROWS = 10_000
MIN_REQUESTS = 10
SEED = 42
SIGNATURE_PURPOSE = "outlier-model"


@dataclass(frozen=True)
class TrainingData:
    """One entry per client and aligned 5 minute bucket."""

    client: NDArray[np.int64]
    start: NDArray[np.int64]  # epoch minute
    counts: Mapping[str, NDArray[np.float64]]


@dataclass(frozen=True)
class FeatureStats:
    median: float
    mad: float


@dataclass(frozen=True)
class TrainedModel:
    estimator: IsolationForest
    row_count: int
    client_count: int
    q50: float
    q999: float
    stats: Mapping[str, FeatureStats]


class InvalidModelError(Exception):
    """The stored model was not written by this installation."""


def feature_matrix(counts: Mapping[str, NDArray[np.float64]]) -> Matrix:
    requests = counts["request_count"]
    evaluated = counts["seq_evaluated"]
    return np.column_stack(
        [
            np.log1p(requests / 5),
            counts["error_count"] / requests,
            counts["auth_failure_count"] / requests,
            np.log1p(counts["distinct_endpoints"]),
            counts["write_count"] / requests,
            counts["delete_count"] / requests,
            np.log1p(counts["distinct_owners"]),
            np.divide(counts["seq_true"], evaluated, out=np.zeros_like(requests), where=evaluated > 0),
        ]
    )


COUNT_FIELDS = (
    "request_count",
    "error_count",
    "auth_failure_count",
    "distinct_endpoints",
    "write_count",
    "delete_count",
    "distinct_owners",
    "seq_true",
    "seq_evaluated",
)


def actor_features(actors: Sequence[ActorWindow]) -> Matrix:
    return feature_matrix(
        {
            name: np.array([getattr(actor, name) for actor in actors], dtype=np.float64)
            for name in COUNT_FIELDS
        }
    )


def train(data: TrainingData) -> TrainedModel | None:
    """Fit a model, or return None when there is too little data."""
    enough = data.counts["request_count"] >= MIN_REQUESTS
    client, start = data.client[enough], data.start[enough]
    if len(client) < MIN_ROWS or len(np.unique(client)) < MIN_CLIENTS:
        return None
    if start.max() - start.min() < MIN_SPAN_MINUTES:
        return None
    matrix = feature_matrix({name: values[enough] for name, values in data.counts.items()})
    if len(matrix) > MAX_ROWS:
        chosen = np.random.default_rng(SEED).choice(len(matrix), MAX_ROWS, replace=False)
        matrix = matrix[np.sort(chosen)]
    estimator = IsolationForest(
        n_estimators=100,
        max_samples=256,
        contamination="auto",
        max_features=1.0,
        bootstrap=False,
        random_state=SEED,
        n_jobs=1,
    ).fit(matrix)
    q50, q999 = np.quantile(-estimator.score_samples(matrix), [0.5, 0.999]).tolist()
    medians = np.median(matrix, axis=0)
    mads = np.median(np.abs(matrix - medians), axis=0)
    stats = {
        name: FeatureStats(float(median), float(mad))
        for name, median, mad in zip(FEATURES, medians, mads, strict=True)
    }
    return TrainedModel(estimator, len(matrix), len(np.unique(client)), q50, q999, stats)


def dump(model: TrainedModel, key: str) -> tuple[bytes, bytes]:
    """Return the compressed estimator and its signature."""
    payload = gzip.compress(pickle.dumps(model.estimator, protocol=pickle.HIGHEST_PROTOCOL))
    return payload, sign(key, SIGNATURE_PURPOSE, payload)


def load_estimator(payload: bytes, signature: bytes, key: str) -> IsolationForest:
    if not hmac.compare_digest(sign(key, SIGNATURE_PURPOSE, payload), signature):
        raise InvalidModelError
    return pickle.loads(gzip.decompress(payload))  # noqa: S301 - the signature proves the origin


@dataclass
class ModelScorer:
    model: TrainedModel
    _scores: dict[ActorWindow, float] = field(default_factory=dict)

    def score(self, actors: Sequence[ActorWindow]) -> list[float]:
        """Normalised scores; 1.0 is as unusual as the top 0.1 percent of the training data.

        Results are remembered, because the current window is the previous one a minute later.
        """
        missing = [actor for actor in actors if actor not in self._scores]
        if missing:
            if len(self._scores) > 5_000:
                self._scores.clear()
                missing = list(actors)
            raw = -self.model.estimator.score_samples(actor_features(missing))
            spread = max(self.model.q999 - self.model.q50, 0.05)
            normalised = ((raw - self.model.q50) / spread).tolist()
            self._scores.update(zip(missing, normalised, strict=True))
        return [self._scores[actor] for actor in actors]

    def explain(self, actor: ActorWindow) -> list[FeatureDeviation]:
        """The three features that are furthest from their usual value."""
        deviations = []
        for name, value in zip(FEATURES, actor_features([actor])[0].tolist(), strict=True):
            stats = self.model.stats[name]
            z = robust_z(value, stats.median, max(MAD_TO_SIGMA * stats.mad, 0.05))
            deviations.append(FeatureDeviation(name, value, stats.median, z))
        return sorted(deviations, key=lambda item: -abs(item.z))[:3]
