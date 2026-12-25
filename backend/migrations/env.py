"""Alembic environment; uses the direct connection, because DDL does not belong behind a pooler."""

import asyncio

from alembic import context
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.core.db import split_url
from app.core.settings import get_settings


def migrate(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=None)
    with context.begin_transaction():
        # Two instances may start at once; the second waits and then finds nothing to do.
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('job:migrations', 0))"))
        context.run_migrations()


async def run() -> None:
    settings = get_settings()
    raw = settings.database_url_direct or settings.database_url
    url, connect_args = split_url(raw.get_secret_value())
    engine = create_async_engine(url, poolclass=NullPool, connect_args=connect_args)
    async with engine.connect() as connection:
        await connection.run_sync(migrate)
        await connection.commit()
    await engine.dispose()


asyncio.run(run())
