"""Fourteen days of synthetic history in memory: baselines, training data and rate samples."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import numpy as np
from apiguardian_sim.events import MINUTE_US, NONE, EventColumns, client_name
from apiguardian_sim.profile import Profile, minute_of
from apiguardian_sim.rollups import ClientFrame, RollupFrame, history, summarise
from apiguardian_sim.routes import ACTIVE_ROUTES, UNMATCHED_INDEX
from numpy.typing import NDArray

from app.detection.baseline import (
    BUCKET_MINUTES,
    MINUTES_PER_DAY,
    OWNER_BUCKET_MINUTES,
    BaselineRow,
    ClientBuckets,
    EndpointBuckets,
    classify_auth,
    client_baselines,
    endpoint_baselines,
    is_sampled,
    minimum_samples,
    service_baseline,
)
from app.detection.histogram import BUCKETS
from app.detection.outlier_model import COUNT_FIELDS, TrainingData
from app.detection.types import Scope

HISTORY_DAYS = 14
CLIENT_DAYS = 7
SETTLED = timedelta(minutes=30)
HISTORY_ROUTES = (*range(len(ACTIVE_ROUTES)), UNMATCHED_INDEX)
ALL_SLOTS = (
    *((Scope.HOUR_OF_WEEK, slot) for slot in range(168)),
    *((Scope.HOUR_OF_DAY, slot) for slot in range(24)),
    (Scope.ALL, 0),
)
_CLIENT_METRICS = {
    "requests_5m": "request_count",
    "deletes_5m": "delete_count",
    "writes_5m": "write_count",
    "auth_failures_5m": "auth_failure_count",
    "resources_5m": "distinct_resources",
}

type Ints = NDArray[np.int64]


@dataclass
class RateSample:
    """Requests per client and minute of one route on one day."""

    clients: set[int] = field(default_factory=set)
    max_rate: int = 0
    hist: Ints = field(default_factory=lambda: np.zeros(BUCKETS, dtype=np.int64))


@dataclass(frozen=True)
class History:
    endpoints: EndpointBuckets
    clients: ClientBuckets
    owners: ClientBuckets
    training: TrainingData
    rates: Mapping[tuple[int, int], RateSample]  # epoch day and route
    expectations: Mapping[int, str]  # route to `auth_expectation`


def generate(profile: Profile, end: datetime, endpoint_ids: Mapping[int, int]) -> History:
    """Draw the history that ends at `end`. `endpoint_ids` maps route numbers to stored ids."""
    last = minute_of(end - SETTLED) // OWNER_BUCKET_MINUTES * OWNER_BUCKET_MINUTES
    stop = end - timedelta(minutes=minute_of(end) - last)
    start = stop - timedelta(days=HISTORY_DAYS)
    endpoints = _empty_buckets(minute_of(start), last, [endpoint_ids[route] for route in HISTORY_ROUTES])
    client_start = last - CLIENT_DAYS * MINUTES_PER_DAY
    clients: list[ClientFrame] = []
    owners: list[ClientFrame] = []
    rates: dict[tuple[int, int], RateSample] = {}
    successes = np.zeros((2, len(HISTORY_ROUTES)), dtype=np.int64)
    for block in history(profile, start, stop):
        frame = summarise(block, BUCKET_MINUTES)
        _fill(endpoints, frame)
        _sample_rates(rates, block)
        for row, name in enumerate(("auth_success_count", "unauth_success_count")):
            column = np.searchsorted(HISTORY_ROUTES, frame.metrics.endpoint)
            np.add.at(successes[row], column, frame.metrics.counts[name])
        if frame.clients.start.max(initial=0) >= client_start:
            clients.append(frame.clients)
            owners.append(summarise(block, OWNER_BUCKET_MINUTES).clients)
    return History(
        endpoints,
        _client_buckets(clients, _CLIENT_METRICS, BUCKET_MINUTES, client_start),
        _client_buckets(owners, {"owners_15m": "distinct_owners"}, OWNER_BUCKET_MINUTES, client_start),
        _training(clients, client_start),
        rates,
        {
            route: classify_auth(authenticated, unauthenticated)
            for route, authenticated, unauthenticated in zip(HISTORY_ROUTES, *successes.tolist(), strict=True)
        },
    )


def baselines(data: History, slots: Iterable[tuple[Scope, int]] = ALL_SLOTS) -> list[BaselineRow]:
    """Baselines of the service and its endpoints for the given slots, and of all clients."""
    buckets = data.endpoints
    totals = buckets.requests.sum(axis=1)
    first_seen = int(buckets.first_seen.min())
    rows: list[BaselineRow] = []
    for scope, slot in slots:
        service = service_baseline(buckets.starts, totals, first_seen, scope, slot)
        found = [*([service] if service else []), *endpoint_baselines(buckets, scope, slot)]
        rows += [row for row in found if row.sample_count >= minimum_samples(scope)]
    return [*rows, *client_baselines(data.clients), *client_baselines(data.owners)]


def _empty_buckets(first: int, last: int, endpoint_ids: list[int]) -> EndpointBuckets:
    starts = np.arange(first, last, BUCKET_MINUTES, dtype=np.int64)
    shape = (len(starts), len(endpoint_ids))
    return EndpointBuckets(
        starts=starts,
        endpoint_ids=endpoint_ids,
        first_seen=np.full(len(endpoint_ids), first, dtype=np.int64),
        requests=np.zeros(shape, dtype=np.int64),
        errors_5xx=np.zeros(shape, dtype=np.int64),
        errors_4xx=np.zeros(shape, dtype=np.int64),
        latency_max=np.zeros(shape),
        latency_hist=np.zeros((*shape, BUCKETS), dtype=np.int64),
    )


def _fill(buckets: EndpointBuckets, frame: RollupFrame) -> None:
    metrics, counts = frame.metrics, frame.metrics.counts
    row = (metrics.start - buckets.starts[0]) // BUCKET_MINUTES
    column = np.searchsorted(np.array(HISTORY_ROUTES), metrics.endpoint)
    buckets.requests[row, column] = counts["request_count"]
    buckets.errors_5xx[row, column] = counts["count_5xx"]
    buckets.errors_4xx[row, column] = counts["count_4xx"] - counts["count_401"] - counts["count_403"]
    buckets.latency_max[row, column] = counts["latency_max_ms"]
    buckets.latency_hist[row, column] = metrics.hist


def _sample_rates(rates: dict[tuple[int, int], RateSample], block: EventColumns) -> None:
    known = block.select(block.client != NONE)
    minute = known.ts // MINUTE_US
    keys = np.stack([minute // MINUTES_PER_DAY, known.endpoint.astype(np.int64), minute, known.client])
    groups, requests = np.unique(keys, axis=1, return_counts=True)
    index = np.clip(np.ceil(4 * np.log2(requests) - 1e-9), 0, BUCKETS - 1).astype(np.int64)
    days_and_routes, member = np.unique(groups[:2], axis=1, return_inverse=True)
    for number, (day, route) in enumerate(days_and_routes.T.tolist()):
        mask = member.ravel() == number
        sample = rates.setdefault((day, route), RateSample())
        sample.clients |= set(groups[3][mask].tolist())
        sample.max_rate = max(sample.max_rate, int(requests[mask].max()))
        sample.hist += np.bincount(index[mask], minlength=BUCKETS)


def _joined(frames: list[ClientFrame], since: int) -> tuple[Any, Any, dict[str, Any]]:
    start = np.concatenate([frame.start for frame in frames])
    is_client = np.concatenate([frame.is_ip for frame in frames]) == 0
    mask = is_client & (start >= since)
    actor = np.concatenate([frame.actor for frame in frames])[mask]
    counts = {
        name: np.concatenate([frame.counts[name] for frame in frames])[mask] for name in frames[0].counts
    }
    return start[mask], actor, counts


def _client_buckets(
    frames: list[ClientFrame], metrics: Mapping[str, str], width: int, since: int
) -> ClientBuckets:
    start, actor, counts = _joined(frames, since)
    sampled = is_sampled(start, width)
    actors, index = np.unique(actor[sampled], return_inverse=True)
    return ClientBuckets(
        [client_name(number) for number in actors.tolist()],
        index.astype(np.int64),
        {metric: counts[name][sampled].astype(np.float64) for metric, name in metrics.items()},
    )


def _training(frames: list[ClientFrame], since: int) -> TrainingData:
    start, actor, counts = _joined(frames, since)
    return TrainingData(actor, start, {name: counts[name].astype(np.float64) for name in COUNT_FIELDS})
