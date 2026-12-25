"""Create or complete the demo workspace: `python -m app.demo.seed [--reset]`."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from datetime import timedelta
from uuid import UUID

from app.ai.client import ModelClient
from app.ai.provider import create_provider
from app.context import AppContext
from app.core.db import Conn, execute, fetch_one, fetch_value
from app.core.logging import configure_logging
from app.core.security import display_prefix, new_public_ref, sha256
from app.core.settings import Settings, get_settings
from app.demo.constants import (
    LIVE_SERVICE_ID,
    LIVE_SERVICE_NAME,
    PARTNER_SERVICE_ID,
    SERVICE_ID,
    SERVICE_NAME,
    TENANT_ID,
    TENANT_NAME,
    USER_NAME,
)
from app.demo.reset import reset

FRESH = timedelta(hours=24)


async def _ensure_service(conn: Conn, service_id: UUID, name: str, public_ref: str) -> None:
    await execute(
        conn,
        """INSERT INTO service (id, tenant_id, name, public_ref) VALUES (:id, :tenant_id, :name, :ref)
           ON CONFLICT (id) DO NOTHING""",
        id=service_id,
        tenant_id=TENANT_ID,
        name=name,
        ref=public_ref,
    )


async def _ensure_live_service(conn: Conn, service_id: UUID, name: str, key_name: str, key: str) -> None:
    """A service that receives its traffic over HTTP, from a separate simulator or an application."""
    _, public_ref, _ = key.split("_", 2)
    await _ensure_service(conn, service_id, name, public_ref)
    await execute(
        conn,
        """INSERT INTO ingest_key (service_id, name, key_hash, display_prefix)
           VALUES (:service_id, :name, :hash, :prefix) ON CONFLICT (key_hash) DO NOTHING""",
        service_id=service_id,
        name=key_name,
        hash=sha256(key),
        prefix=display_prefix(key),
    )


async def ensure_workspace(ctx: AppContext) -> None:
    settings = ctx.settings
    assert settings.demo_password is not None
    password = settings.demo_password.get_secret_value()
    email = settings.demo_email.strip().lower()
    async with ctx.db.begin() as conn:
        user = await fetch_one(conn, "SELECT * FROM app_user WHERE email = :email", email=email)
    if user is not None and user["tenant_id"] != TENANT_ID:
        raise SystemExit("DEMO_EMAIL belongs to an account of another workspace.")
    matches = user is not None and await ctx.passwords.verify(user["password_hash"], password)
    password_hash = user["password_hash"] if user and matches else await ctx.passwords.hash(password)
    async with ctx.db.begin() as conn:
        await execute(
            conn,
            """INSERT INTO tenant (id, name, is_demo) VALUES (:id, :name, true)
               ON CONFLICT (id) DO NOTHING""",
            id=TENANT_ID,
            name=TENANT_NAME,
        )
        await execute(
            conn,
            """INSERT INTO app_user (tenant_id, email, display_name, password_hash, role)
               VALUES (:tenant_id, :email, :name, :hash, 'ANALYST')
               ON CONFLICT (email) DO UPDATE SET password_hash = EXCLUDED.password_hash""",
            tenant_id=TENANT_ID,
            email=email,
            name=USER_NAME,
            hash=password_hash,
        )
        await _ensure_service(conn, SERVICE_ID, SERVICE_NAME, new_public_ref())
        if settings.simulator_ingest_key is not None:
            key = settings.simulator_ingest_key.get_secret_value()
            await _ensure_live_service(conn, LIVE_SERVICE_ID, LIVE_SERVICE_NAME, "Simulator", key)
        if settings.demo_partner_name is not None and settings.demo_partner_key is not None:
            name, key = settings.demo_partner_name, settings.demo_partner_key.get_secret_value()
            await _ensure_live_service(conn, PARTNER_SERVICE_ID, name, name, key)


async def seed(settings: Settings, *, force: bool) -> str:
    ctx = AppContext.create(settings, pool_size=2, max_overflow=1)
    try:
        await ensure_workspace(ctx)
        async with ctx.db.begin() as conn:
            last = await fetch_value(conn, "SELECT demo_reset_at FROM tenant WHERE id = :id", id=TENANT_ID)
        if not force and last is not None and ctx.clock.now() - last < FRESH:
            return "The demo workspace is up to date."
        await reset(ctx, ModelClient(ctx, create_provider(settings)))
        return "The demo workspace was created or reset."
    finally:
        await ctx.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.demo.seed", description=__doc__)
    parser.add_argument("--reset", action="store_true", help="write fresh history even if it is recent")
    arguments = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level)
    if not settings.demo_mode:
        print("DEMO_MODE is not enabled.", file=sys.stderr)
        return 2
    print(asyncio.run(seed(settings, force=arguments.reset)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
