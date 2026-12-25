from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from app.core.db import Conn, Row, execute, fetch_one, fetch_value


async def cached(conn: Conn, key: bytes) -> Any | None:
    return await fetch_value(conn, "SELECT content FROM ai_cache WHERE input_hash = :key", key=key)


async def put_cache(conn: Conn, key: bytes, purpose: str, content: Any, now: datetime) -> None:
    await execute(
        conn,
        """INSERT INTO ai_cache (input_hash, purpose, content, created_at)
           VALUES (:key, :purpose, CAST(:content AS jsonb), :now)
           ON CONFLICT (input_hash) DO UPDATE SET content = EXCLUDED.content, created_at = :now""",
        key=key,
        purpose=purpose,
        content=json.dumps(content),
        now=now,
    )


async def record_request(conn: Conn, **values: Any) -> None:
    names = ", ".join(values)
    parameters = ", ".join(f":{name}" for name in values)
    await execute(conn, f"INSERT INTO ai_requests ({names}) VALUES ({parameters})", **values)


async def stored_report(conn: Conn, incident_id: UUID) -> Row | None:
    return await fetch_one(conn, "SELECT * FROM ai_report WHERE incident_id = :id", id=incident_id)


async def save_report(conn: Conn, **values: Any) -> Row:
    values["content"] = json.dumps(values["content"])
    values["evidence"] = json.dumps(values["evidence"])
    names = ", ".join(values)
    parameters = ", ".join(
        f"CAST(:{name} AS jsonb)" if name in {"content", "evidence"} else f":{name}" for name in values
    )
    updates = ", ".join(f"{name} = EXCLUDED.{name}" for name in values if name != "incident_id")
    row = await fetch_one(
        conn,
        f"""INSERT INTO ai_report ({names}) VALUES ({parameters})
            ON CONFLICT (incident_id) DO UPDATE SET {updates} RETURNING *""",
        **values,
    )
    assert row is not None
    return row
