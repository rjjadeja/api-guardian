"""Writing generated rollups directly, for periods without raw events."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import fields
from datetime import datetime
from operator import attrgetter
from typing import Any

from apiguardian_sim.rollups import ClientRouteRow, ClientRow, MetricRow, Rollups

from app.core.db import Conn, copy_rows, execute
from app.demo.constants import SERVICE_ID

_TABLES: tuple[tuple[str, type], ...] = (
    ("metric_minute", MetricRow),
    ("client_minute", ClientRow),
    ("client_route_minute", ClientRouteRow),
)


async def write_rollups(conn: Conn, rollups: Rollups) -> None:
    rows: tuple[Sequence[Any], ...] = (rollups.metrics, rollups.clients, rollups.client_routes)
    for (table, row_type), items in zip(_TABLES, rows, strict=True):
        names = [field.name for field in fields(row_type)]
        await copy_rows(conn, table, ["service_id", *names], _records(items, names))


def _records(items: Iterable[Any], names: Sequence[str]) -> Iterable[tuple[Any, ...]]:
    values = attrgetter(*names)
    return ((SERVICE_ID, *values(item)) for item in items)


async def delete_rollups(conn: Conn, start: datetime | None = None) -> None:
    """Remove the rollups of the demo service, all of them or those since `start`."""
    condition = "" if start is None else "AND minute >= :start"
    params = {} if start is None else {"start": start}
    for table, _ in _TABLES:
        await execute(
            conn, f"DELETE FROM {table} WHERE service_id = :id {condition}", id=SERVICE_ID, **params
        )
