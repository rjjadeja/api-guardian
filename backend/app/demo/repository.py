from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from app.core.db import Conn, Row, execute, fetch_all, fetch_one, fetch_value
from app.demo.constants import SERVICE_ID


async def demo_service_exists(conn: Conn) -> bool:
    return bool(
        await fetch_value(conn, "SELECT EXISTS (SELECT 1 FROM service WHERE id = :id)", id=SERVICE_ID)
    )


async def running(conn: Conn) -> Row | None:
    return await fetch_one(
        conn, "SELECT * FROM simulator_run WHERE service_id = :id AND state = 'RUNNING'", id=SERVICE_ID
    )


async def finish(conn: Conn, run_id: UUID, state: str) -> None:
    await execute(
        conn,
        "UPDATE simulator_run SET state = :state WHERE id = :id AND state = 'RUNNING'",
        id=run_id,
        state=state,
    )


async def advance(conn: Conn, run_id: UUID, until: datetime) -> None:
    """Store the progress; a run that has reached its end is complete."""
    await execute(
        conn,
        """UPDATE simulator_run SET generated_until = least(ends_at, :until),
             state = CASE WHEN ends_at <= :until THEN 'COMPLETED' ELSE state END
           WHERE id = :id AND state = 'RUNNING'""",
        id=run_id,
        until=until,
    )


async def insert_run(
    conn: Conn,
    name: str,
    seed: int,
    user_id: UUID,
    started_at: datetime,
    ends_at: datetime,
    expected: Sequence[Mapping[str, Any]],
) -> Row | None:
    """Return None when another scenario is running."""
    return await fetch_one(
        conn,
        """INSERT INTO simulator_run
             (service_id, scenario, seed, state, started_by, started_at, ends_at, generated_until, expected)
           VALUES (:service_id, :name, :seed, 'RUNNING', :user_id, :started_at, :ends_at, :started_at,
                   CAST(:expected AS jsonb))
           ON CONFLICT (service_id) WHERE state = 'RUNNING' DO NOTHING RETURNING *""",
        service_id=SERVICE_ID,
        name=name,
        seed=seed,
        user_id=user_id,
        started_at=started_at,
        ends_at=ends_at,
        expected=json.dumps(expected),
    )


async def list_runs(conn: Conn, limit: int, offset: int) -> tuple[int, Sequence[Row]]:
    total = await fetch_value(
        conn, "SELECT count(*) FROM simulator_run WHERE service_id = :id", id=SERVICE_ID
    )
    rows = await fetch_all(
        conn,
        """SELECT * FROM simulator_run WHERE service_id = :id
           ORDER BY started_at DESC, id LIMIT :limit OFFSET :offset""",
        id=SERVICE_ID,
        limit=limit,
        offset=offset,
    )
    return int(total), rows


async def get_run(conn: Conn, run_id: UUID) -> Row | None:
    return await fetch_one(
        conn, "SELECT * FROM simulator_run WHERE id = :id AND service_id = :service_id",
        id=run_id, service_id=SERVICE_ID,
    )  # fmt: skip


async def earlier_runs(conn: Conn, name: str, before: datetime) -> int:
    return int(
        await fetch_value(
            conn,
            """SELECT count(*) FROM simulator_run
               WHERE service_id = :id AND scenario = :name AND started_at < :before""",
            id=SERVICE_ID,
            name=name,
            before=before,
        )
    )


async def last_seen(conn: Conn, method: str, route: str) -> datetime | None:
    value: datetime | None = await fetch_value(
        conn,
        "SELECT last_seen_at FROM endpoint WHERE service_id = :id AND method = :method AND route = :route",
        id=SERVICE_ID,
        method=method,
        route=route,
    )
    return value
