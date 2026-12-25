"""Baselines: median, spread and 99th percentile of 5 and 15 minute buckets.

The arithmetic works on arrays and does not know where they come from, so the worker (database) and the
evaluation (memory) share it.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

import numpy as np
from numpy.typing import NDArray

from app.core.clock import hour_of_week
from app.detection.defaults import CLIENT_FACTOR, CLIENT_MIN_SAMPLES, FALLBACK, PEERS_MIN_SAMPLES
from app.detection.histogram import BUCKETS
from app.detection.types import Baseline, EndpointId, Scope, SubjectKind

type Array = NDArray[np.float64]
type IntArray = NDArray[np.int64]

PEERS = "PEERS"
BUCKET_MINUTES = 5
OWNER_BUCKET_MINUTES = 15
SAMPLED_ONE_IN = 6
RATIO_MIN_REQUESTS = 20
P95_MIN_REQUESTS = 30
P99_MIN_REQUESTS = 200
MINUTES_PER_DAY = 1440
_THURSDAY = 3  # weekday of 1970-01-01 when Monday is 0

_UPPER = 2.0 ** (np.arange(BUCKETS) / 4)
_LOWER = np.concatenate([[0.0], _UPPER[:-1]])


@dataclass(frozen=True)
class BaselineRow:
    subject_kind: str
    subject_key: str
    metric: str
    scope: Scope
    slot: int
    sample_count: int
    median: float
    mad: float
    p99: float


@dataclass(frozen=True)
class EndpointBuckets:
    """Dense 5 minute buckets: axis 0 is the bucket, axis 1 the endpoint."""

    starts: IntArray  # epoch minutes
    endpoint_ids: Sequence[EndpointId]
    first_seen: IntArray  # epoch minutes
    requests: IntArray
    errors_5xx: IntArray
    errors_4xx: IntArray  # without 401 and 403
    latency_max: Array
    latency_hist: IntArray

    def select(self, mask: NDArray[np.bool_]) -> EndpointBuckets:
        return EndpointBuckets(
            self.starts[mask],
            self.endpoint_ids,
            self.first_seen,
            self.requests[mask],
            self.errors_5xx[mask],
            self.errors_4xx[mask],
            self.latency_max[mask],
            self.latency_hist[mask],
        )


@dataclass(frozen=True)
class ClientBuckets:
    """One entry per client and bucket in which the client was active."""

    keys: Sequence[str]
    client: IntArray  # index into `keys`
    metrics: Mapping[str, Array]


def weekly_slot(starts: IntArray) -> IntArray:
    return np.asarray(((starts // MINUTES_PER_DAY + _THURSDAY) % 7) * 24 + starts // 60 % 24, dtype=np.int64)


def is_sampled(starts: IntArray, width: int = BUCKET_MINUTES) -> NDArray[np.bool_]:
    """One bucket in six. The position moves with the hour and the day, so hourly jobs are not missed."""
    number = starts // width
    return np.asarray((number + starts // 60 + starts // MINUTES_PER_DAY) % SAMPLED_ONE_IN == 0)


def minimum_samples(scope: Scope) -> int:
    return next(minimum for candidate, minimum, _ in FALLBACK if candidate is scope)


def in_scope(starts: IntArray, scope: Scope, slot: int) -> NDArray[np.bool_]:
    if scope is Scope.ALL:
        return is_sampled(starts)
    slots = weekly_slot(starts)
    return np.asarray((slots if scope is Scope.HOUR_OF_WEEK else slots % 24) == slot)


def usable_buckets(
    covered: Iterable[int], excluded: Sequence[tuple[int, int]], newest: int, width: int
) -> list[int]:
    """Starts of the buckets in which every minute was covered and no incident was going on.

    All values are epoch minutes; an incident is a range that includes both ends, and a bucket has to end
    at or before `newest`.
    """
    counts: dict[int, int] = {}
    for minute in covered:
        start = minute - minute % width
        counts[start] = counts.get(start, 0) + 1
    return [
        start
        for start, count in sorted(counts.items())
        if count == width
        and start + width <= newest
        and not any(first < start + width and last >= start for first, last in excluded)
    ]


def histogram_quantiles(hist: IntArray, maximum: Array, q: float) -> Array:
    """Vectorised form of `histogram.quantile` for non-empty histograms, axis 0 is the row."""
    cumulative = np.cumsum(hist, axis=1)
    rank = q * cumulative[:, -1]
    index = np.argmax((cumulative >= rank[:, None]) & (hist > 0), axis=1)
    rows = np.arange(len(hist))
    count = hist[rows, index]
    share = np.clip((rank - (cumulative[rows, index] - count)) / count, 0.0, None)
    lower = np.where(index == 0, 1.0, _LOWER[index])
    value = np.where(index == 0, share, lower * (_UPPER[index] / lower) ** share)
    return np.asarray(np.minimum(maximum, value))


def statistics(values: Array) -> tuple[float, float, float]:
    median = float(np.median(values))
    return median, float(np.median(np.abs(values - median))), float(np.percentile(values, 99))


def _row(kind: str, key: str, metric: str, scope: Scope, slot: int, values: Array) -> BaselineRow:
    return BaselineRow(kind, key, metric, scope, slot, len(values), *statistics(values))


def service_baseline(
    starts: IntArray, requests: IntArray, first_seen: int, scope: Scope, slot: int
) -> BaselineRow | None:
    """Baseline of all requests together. `requests` has one total per bucket start."""
    selected = in_scope(starts, scope, slot) & (starts + BUCKET_MINUTES > first_seen)
    if not selected.any():
        return None
    totals = requests[selected].astype(np.float64)
    return _row(SubjectKind.SERVICE, "", "requests_5m", scope, slot, totals)


def endpoint_baselines(buckets: EndpointBuckets, scope: Scope, slot: int) -> Iterator[BaselineRow]:
    """Baselines of each endpoint for one slot."""
    selected = buckets.select(in_scope(buckets.starts, scope, slot))
    if len(selected.starts) == 0:
        return
    known = selected.starts[:, None] + BUCKET_MINUTES > selected.first_seen[None, :]
    for column, endpoint_id in enumerate(selected.endpoint_ids):
        for metric, values in _endpoint_samples(selected, column, known[:, column]):
            if len(values):
                yield _row(SubjectKind.ENDPOINT, str(endpoint_id), metric, scope, slot, values)


def _endpoint_samples(
    buckets: EndpointBuckets, column: int, known: NDArray[np.bool_]
) -> Iterator[tuple[str, Array]]:
    requests = buckets.requests[:, column]
    yield "requests_5m", requests[known].astype(np.float64)
    enough = requests >= RATIO_MIN_REQUESTS
    yield "ratio_5xx_5m", buckets.errors_5xx[enough, column] / requests[enough]
    yield "ratio_4xx_5m", buckets.errors_4xx[enough, column] / requests[enough]
    for metric, q, minimum in (("ln_p95_5m", 0.95, P95_MIN_REQUESTS), ("ln_p99_5m", 0.99, P99_MIN_REQUESTS)):
        enough = requests >= minimum
        percentile = histogram_quantiles(
            buckets.latency_hist[enough, column], buckets.latency_max[enough, column], q
        )
        yield metric, np.log(np.maximum(percentile, 1.0))


def client_baselines(buckets: ClientBuckets) -> Iterator[BaselineRow]:
    """Baselines of every client with enough history, and of all clients together."""
    order = np.argsort(buckets.client, kind="stable")
    ordered = buckets.client[order]
    clients, first = np.unique(ordered, return_index=True)
    for metric, values in buckets.metrics.items():
        if len(values) == 0:
            continue
        yield _row(PEERS, "", metric, Scope.ALL, 0, values)
        for client, own in zip(clients.tolist(), np.split(values[order], first[1:]), strict=True):
            if len(own) >= CLIENT_MIN_SAMPLES:
                yield _row(SubjectKind.CLIENT, buckets.keys[client], metric, Scope.ALL, 0, own)


class BaselineTable:
    """Baselines of one service, resolved for the hour of one moment."""

    def __init__(self, rows: Iterable[BaselineRow], moment: datetime) -> None:
        slot = hour_of_week(moment)
        wanted = {Scope.HOUR_OF_WEEK: slot, Scope.HOUR_OF_DAY: slot % 24, Scope.ALL: 0}
        self._rows = {
            (row.subject_kind, row.subject_key, row.metric, row.scope): row
            for row in rows
            if row.slot == wanted[row.scope]
        }

    def service(self, metric: str) -> Baseline | None:
        return self._with_fallback(SubjectKind.SERVICE, "", metric)

    def endpoint(self, endpoint_id: EndpointId, metric: str) -> Baseline | None:
        return self._with_fallback(SubjectKind.ENDPOINT, str(endpoint_id), metric)

    def client(self, key: str, metric: str) -> Baseline | None:
        return self._single(SubjectKind.CLIENT, key, metric, Scope.ALL, CLIENT_MIN_SAMPLES, CLIENT_FACTOR)

    def peers(self, metric: str) -> Baseline | None:
        return self._single(PEERS, "", metric, Scope.ALL, PEERS_MIN_SAMPLES, CLIENT_FACTOR)

    def _with_fallback(self, kind: str, key: str, metric: str) -> Baseline | None:
        for scope, minimum, factor in FALLBACK:
            if found := self._single(kind, key, metric, scope, minimum, factor):
                return found
        return None

    def _single(
        self, kind: str, key: str, metric: str, scope: Scope, minimum: int, factor: float
    ) -> Baseline | None:
        row = self._rows.get((kind, key, metric, scope))
        if row is None or row.sample_count < minimum:
            return None
        return Baseline(row.median, row.mad, row.p99, row.sample_count, scope, factor)


def classify_auth(authenticated: int, unauthenticated: int) -> str:
    """Whether an endpoint demands credentials, judged from its successful responses."""
    total = authenticated + unauthenticated
    if authenticated >= 20 and unauthenticated < 0.01 * total:
        return "REQUIRED"
    return "OPEN" if total >= 20 and unauthenticated >= 0.01 * total else "UNKNOWN"
