"""Computation of baselines and models from stored rollups."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import asdict
from datetime import datetime, timedelta
from uuid import UUID

import numpy as np

from app.core.clock import MINUTE, floor_minute, hour_of_week
from app.core.db import Conn, Row, execute, fetch_one
from app.detection import baseline_repository as repository
from app.detection.baseline import (
    BUCKET_MINUTES,
    OWNER_BUCKET_MINUTES,
    PEERS,
    BaselineRow,
    client_baselines,
    endpoint_baselines,
    is_sampled,
    minimum_samples,
    service_baseline,
)
from app.detection.outlier_model import (
    COUNT_FIELDS,
    LIBRARY_VERSION,
    SEED,
    FeatureStats,
    TrainedModel,
    TrainingData,
    dump,
    load_estimator,
    train,
)
from app.detection.types import Scope, SubjectKind

SLOT_AGE = timedelta(days=6)
GENERAL_AGE = timedelta(hours=6)
MODEL_AGE = timedelta(hours=6)
BASELINE_LIFETIME = timedelta(days=28)
MAX_TRAINING_BUCKETS = 1_000
MODELS_KEPT = 2
_TRAFFIC_KINDS = (SubjectKind.SERVICE, SubjectKind.ENDPOINT)

type Slot = tuple[Scope, int]


def slots_of(moment: datetime) -> list[Slot]:
    week = hour_of_week(moment)
    return [(Scope.HOUR_OF_WEEK, week), (Scope.HOUR_OF_DAY, week % 24)]


async def outdated_slots(
    conn: Conn, service_id: UUID, slots: Iterable[Slot], now: datetime, age: timedelta
) -> list[Slot]:
    """The slots without baselines, or with baselines older than `age`."""
    result = []
    for scope, slot in slots:
        newest = await repository.newest_computation(conn, service_id, scope, slot, _TRAFFIC_KINDS)
        if newest is None or now - newest > age:
            result.append((scope, slot))
    return result


async def compute_slots(
    conn: Conn, service_id: UUID, slots: Sequence[Slot], history: timedelta, now: datetime
) -> None:
    """Compute baselines of the service and its endpoints. All slots belong to one hour, or are `ALL`."""
    general = any(scope is Scope.ALL for scope, _ in slots)
    hour = None if general else slots[0][1] % 24
    starts = await repository.bucket_starts(conn, service_id, now, history, BUCKET_MINUTES, hour)
    if general:
        starts = [start for start in starts if is_sampled(np.array([start]))[0]]
    endpoints = await repository.endpoints_of(conn, service_id)
    if not starts or not endpoints:
        return
    totals = np.zeros(len(starts), dtype=np.int64)
    rows: list[BaselineRow] = []
    for first in range(0, len(endpoints), repository.ENDPOINTS_AT_ONCE):
        chunk = endpoints[first : first + repository.ENDPOINTS_AT_ONCE]
        buckets = await repository.endpoint_buckets(conn, service_id, starts, chunk)
        totals += buckets.requests.sum(axis=1)
        for scope, slot in slots:
            rows += _sufficient(endpoint_baselines(buckets, scope, slot))
    first_seen = min(repository.epoch_minute(seen) for _, seen in endpoints)
    for scope, slot in slots:
        row = service_baseline(np.array(starts, dtype=np.int64), totals, first_seen, scope, slot)
        rows += _sufficient([row] if row else [])
    await repository.save_baselines(conn, service_id, rows, now)


def _sufficient(rows: Iterable[BaselineRow]) -> Iterator[BaselineRow]:
    """A baseline with too few samples is never used and must not replace a good one."""
    return (row for row in rows if row.sample_count >= minimum_samples(row.scope))


async def compute_clients(conn: Conn, service_id: UUID, history: timedelta, now: datetime) -> None:
    for width in (BUCKET_MINUTES, OWNER_BUCKET_MINUTES):
        starts = await repository.bucket_starts(conn, service_id, now, history, width)
        sampled = [start for start in starts if is_sampled(np.array([start]), width)[0]]
        if not sampled:
            continue
        load = repository.client_buckets if width == BUCKET_MINUTES else repository.owner_buckets
        buckets = await load(conn, service_id, sampled)
        await repository.save_baselines(conn, service_id, list(client_baselines(buckets)), now)


async def refresh_general(
    conn: Conn, service_id: UUID, history: timedelta, client_history: timedelta, now: datetime
) -> None:
    """Everything that does not belong to an hour: scope ALL, clients, peers and credentials."""
    await compute_slots(conn, service_id, [(Scope.ALL, 0)], history, now)
    await compute_clients(conn, service_id, client_history, now)
    await repository.update_auth_expectations(conn, service_id)


async def general_is_outdated(conn: Conn, service_id: UUID, now: datetime) -> bool:
    kinds = (*_TRAFFIC_KINDS, PEERS)
    newest = await repository.newest_computation(conn, service_id, Scope.ALL, 0, kinds)
    return newest is None or now - newest > GENERAL_AGE


async def newest_model(conn: Conn, service_id: UUID) -> Row | None:
    return await fetch_one(
        conn,
        """SELECT id, trained_at, library_version FROM model_artifact
           WHERE service_id = :id ORDER BY trained_at DESC LIMIT 1""",
        id=service_id,
    )


async def model_is_outdated(conn: Conn, service_id: UUID, now: datetime) -> bool:
    newest = await newest_model(conn, service_id)
    return (
        newest is None
        or newest["library_version"] != LIBRARY_VERSION
        or now - newest["trained_at"] > MODEL_AGE
    )


async def train_model(
    conn: Conn, service_id: UUID, history: timedelta, now: datetime, key: str
) -> TrainedModel | None:
    starts = await repository.bucket_starts(conn, service_id, now, history, BUCKET_MINUTES)
    if len(starts) > MAX_TRAINING_BUCKETS:
        chosen = np.random.default_rng(SEED).choice(starts, MAX_TRAINING_BUCKETS, replace=False)
        starts = sorted(chosen.tolist())
    columns = await repository.training_rows(conn, service_id, starts) if starts else {}
    if not columns or not columns["client"]:
        return None
    model = train(
        TrainingData(
            np.array(columns["client"], dtype=np.int64),
            np.array(columns["start"], dtype=np.int64),
            {name: np.array(columns[name], dtype=np.float64) for name in COUNT_FIELDS},
        )
    )
    if model is not None:
        await save_model(conn, service_id, model, now, key)
    return model


async def save_model(conn: Conn, service_id: UUID, model: TrainedModel, now: datetime, key: str) -> None:
    payload, signature = dump(model, key)
    await execute(
        conn,
        """INSERT INTO model_artifact (service_id, trained_at, library_version, row_count, client_count,
             score_q50, score_q999, feature_stats, payload, payload_hmac)
           VALUES (:service_id, :now, :version, :rows, :clients, :q50, :q999, CAST(:stats AS jsonb),
             :payload, :signature)
           ON CONFLICT (service_id, trained_at) DO NOTHING""",
        service_id=service_id,
        now=now,
        version=LIBRARY_VERSION,
        rows=model.row_count,
        clients=model.client_count,
        q50=model.q50,
        q999=model.q999,
        stats=json.dumps({name: asdict(stats) for name, stats in model.stats.items()}),
        payload=payload,
        signature=signature,
    )
    await execute(
        conn,
        """DELETE FROM model_artifact WHERE service_id = :service_id AND id NOT IN (
             SELECT id FROM model_artifact WHERE service_id = :service_id
             ORDER BY trained_at DESC LIMIT :kept)""",
        service_id=service_id,
        kept=MODELS_KEPT,
    )


async def load_model(conn: Conn, model_id: UUID, key: str) -> TrainedModel | None:
    row = await fetch_one(conn, "SELECT * FROM model_artifact WHERE id = :id", id=model_id)
    if row is None:
        return None
    stats = {name: FeatureStats(**values) for name, values in row["feature_stats"].items()}
    estimator = load_estimator(row["payload"], row["payload_hmac"], key)
    return TrainedModel(
        estimator, row["row_count"], row["client_count"], row["score_q50"], row["score_q999"], stats
    )


def next_hour(now: datetime) -> datetime:
    current = floor_minute(now)
    return current + (60 - current.minute) * MINUTE
