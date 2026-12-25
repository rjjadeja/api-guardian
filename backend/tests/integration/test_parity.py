"""The database and the evaluation in memory have to see the same numbers."""

from __future__ import annotations

from dataclasses import asdict, fields
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from apiguardian_sim.events import iter_events
from apiguardian_sim.profile import Profile
from apiguardian_sim.rollups import ClientRouteRow, ClientRow, MetricRow, Rollups, aggregate
from apiguardian_sim.scenarios import Simulation, create_scenario

from app.context import AppContext
from app.core.clock import MINUTE
from app.demo.traffic import stored_event
from app.detection.sql_store import SqlRollupStore
from app.detection.store import ContributionSubject
from app.detection.types import DetectionType, SubjectKind
from app.evaluation.memory_store import MemoryRollupStore
from app.ingestion.persist import BatchStore
from app.ingestion.schemas import MAX_EVENTS, QueuedBatch
from app.metrics.rollup import rollup_dirty

from .conftest import START, Rows, Service

END = START.replace(second=0)
SCENARIOS = ("credential_stuffing", "id_enumeration", "cross_tenant_walk", "bulk_deletion")
TABLES: tuple[tuple[str, str, type, str], ...] = (
    ("metrics", "metric_minute", MetricRow, "minute, endpoint_id"),
    ("clients", "client_minute", ClientRow, 'minute, actor_kind COLLATE "C", actor_key COLLATE "C"'),
    ("client_routes", "client_route_minute", ClientRouteRow,
     'minute, actor_kind COLLATE "C", actor_key COLLATE "C", endpoint_id'),
)  # fmt: skip


def same(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Equal, apart from rounding: the database stores latencies as 4 byte numbers."""
    assert left.keys() == right.keys()
    return all(
        value == pytest.approx(right[name], rel=1e-5) if isinstance(value, float) else value == right[name]
        for name, value in left.items()
    )


async def load(ctx: AppContext, service: Service, rows: Rows, name: str) -> Rollups:
    """Store twenty minutes with a scenario in the database and return the rows computed in Python."""
    profile = Profile(11)
    scenario = create_scenario(name, profile, 5, END - 10 * MINUTE, live=True)
    events = list(iter_events(Simulation(profile, [scenario]).events(END - 20 * MINUTE, END)))
    store = BatchStore(ctx.db, ctx.clock)
    for first in range(0, len(events), MAX_EVENTS):
        await store.persist(
            QueuedBatch(
                service_id=service.id,
                batch_id=uuid4(),
                received_at=ctx.clock.now(),
                sdk_name="simulator",
                sdk_version="1.0.0",
                events=[stored_event(event) for event in events[first : first + MAX_EVENTS]],
            )
        )
    await rollup_dirty(ctx.db, ctx.clock)
    endpoints = await rows("SELECT id, method, route, is_sensitive FROM endpoint")
    ids = {(row["method"], row["route"]): row["id"] for row in endpoints}
    return aggregate(events, ids, {row["id"] for row in endpoints if row["is_sensitive"]})


@pytest.mark.parametrize("name", SCENARIOS)
async def test_rollup_rows(ctx: AppContext, service: Service, rows: Rows, name: str) -> None:
    expected = await load(ctx, service, rows, name)
    for attribute, table, row_type, order in TABLES:
        names = ", ".join(field.name for field in fields(row_type))
        stored = await rows(f"SELECT {names} FROM {table} ORDER BY {order}")
        computed: list[dict[str, Any]] = [asdict(row) for row in getattr(expected, attribute)]
        assert len(stored) == len(computed) > 0
        for left, right in zip(stored, computed, strict=True):
            assert same(left, right) if attribute == "metrics" else left == right


@pytest.mark.parametrize("name", SCENARIOS)
async def test_windows(ctx: AppContext, service: Service, rows: Rows, name: str) -> None:
    memory = MemoryRollupStore(await load(ctx, service, rows, name))
    async with ctx.db.begin() as conn:
        sql = SqlRollupStore(conn, service.id)
        for back in (0, 3, 7):
            end = END - back * MINUTE
            left, right = await sql.window(end, {}), await memory.window(end, {})
            assert left.endpoints_15m.keys() == right.endpoints_15m.keys()
            for ours, theirs in zip(
                [left.endpoints_15m, *left.endpoints_5m],
                [right.endpoints_15m, *right.endpoints_5m],
                strict=True,
            ):
                for endpoint_id, window in ours.items():
                    values, others = asdict(window), asdict(theirs[endpoint_id])
                    if ours is left.endpoints_15m:
                        # Only the short windows need the histogram.
                        del values["latency_hist"], others["latency_hist"]
                    assert same(values, others)
            assert left.actors_5m == right.actors_5m
            assert sorted(left.clients_15m, key=str) == sorted(right.clients_15m, key=str)
            assert sorted(left.routes_5m, key=str) == sorted(right.routes_5m, key=str)


async def test_details_for_onset_and_timeline(ctx: AppContext, service: Service, rows: Rows) -> None:
    rollups = await load(ctx, service, rows, "bulk_deletion")
    memory = MemoryRollupStore(rollups)
    start = END - timedelta(minutes=15)
    deletions = max(rollups.clients, key=lambda row: row.delete_count)
    subjects = [
        ContributionSubject(
            DetectionType.DESTRUCTIVE_BURST, "delete", SubjectKind.CLIENT, deletions.actor_key, None
        ),
        ContributionSubject(DetectionType.AUTH_FAILURE_BURST, "", SubjectKind.IP, "192.0.2.1", None),
        ContributionSubject(
            DetectionType.TRAFFIC_SPIKE, "", SubjectKind.ENDPOINT, "", rollups.metrics[0].endpoint_id
        ),
    ]
    async with ctx.db.begin() as conn:
        sql = SqlRollupStore(conn, service.id)
        for subject in subjects:
            found = await sql.first_contribution(subject, start, END)
            assert found == await memory.first_contribution(subject, start, END)
        assert await sql.service_minutes(start, END) == await memory.service_minutes(start, END)
        endpoint_id = rollups.metrics[0].endpoint_id
        stored = await sql.endpoint_minutes(endpoint_id, start, END)
        computed = await memory.endpoint_minutes(endpoint_id, start, END)
        assert len(stored) == len(computed) > 0
        assert all(same(asdict(a), asdict(b)) for a, b in zip(stored, computed, strict=True))
