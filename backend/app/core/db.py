"""Async database access."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

from sqlalchemy import RowMapping, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

type Row = RowMapping
type Conn = AsyncConnection


def split_url(raw: str) -> tuple[URL, dict[str, Any]]:
    """Return an asyncpg URL and the connect arguments it needs.

    Hosting providers hand out libpq style URLs; asyncpg does not know `sslmode` or `channel_binding`.
    """
    url = make_url(raw).set(drivername="postgresql+asyncpg")
    query = dict(url.query)
    sslmode = query.pop("sslmode", None)
    query.pop("channel_binding", None)
    connect_args: dict[str, Any] = {
        # A transaction mode pooler hands each transaction another server connection,
        # so statements must be neither cached nor share names.
        "statement_cache_size": 0,
        "prepared_statement_cache_size": 0,
        "prepared_statement_name_func": lambda: f"__ag_{uuid4().hex}__",
        "timeout": 10,
    }
    if sslmode is not None and sslmode != "disable":
        connect_args["ssl"] = "require" if sslmode in {"allow", "prefer", "require"} else sslmode
    return url.set(query=query), connect_args


class Database:
    def __init__(self, url: str, pool_size: int, max_overflow: int) -> None:
        parsed, connect_args = split_url(url)
        self.engine: AsyncEngine = create_async_engine(
            parsed,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_timeout=10,
            pool_recycle=280,
            pool_pre_ping=True,
            connect_args=connect_args,
            # Values may identify customers of our users and must not reach the logs.
            hide_parameters=True,
        )

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[AsyncConnection]:
        async with self.engine.begin() as conn:
            yield conn

    async def ping(self) -> None:
        async with self.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def close(self) -> None:
        await self.engine.dispose()


async def fetch_all(conn: Conn, sql: str, **params: Any) -> Sequence[Row]:
    return (await conn.execute(text(sql), params)).mappings().all()


async def fetch_one(conn: Conn, sql: str, **params: Any) -> Row | None:
    return (await conn.execute(text(sql), params)).mappings().first()


async def fetch_value(conn: Conn, sql: str, **params: Any) -> Any:
    return (await conn.execute(text(sql), params)).scalar()


async def execute(conn: Conn, sql: str, **params: Any) -> int:
    """Run a statement and return the number of affected rows."""
    return int((await conn.execute(text(sql), params)).rowcount)


async def copy_rows(conn: Conn, table: str, columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> None:
    """COPY rows inside the transaction that `conn` has already started."""
    raw = await conn.get_raw_connection()
    driver: Any = raw.driver_connection
    await driver.copy_records_to_table(table, records=rows, columns=list(columns))


async def try_lock(conn: Conn, name: str) -> bool:
    """Transaction level advisory lock; session level locks do not survive a transaction pooler."""
    return bool(
        await fetch_value(conn, "SELECT pg_try_advisory_xact_lock(hashtextextended(:name, 0))", name=name)
    )


async def lock(conn: Conn, name: str) -> None:
    await conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 0))"), {"name": name})
