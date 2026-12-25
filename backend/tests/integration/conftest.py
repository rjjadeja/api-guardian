"""Tests against real PostgreSQL and Redis; only the clock and the queue are replaced."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from alembic import command
from alembic.config import Config

from app.context import AppContext
from app.core.clock import FrozenClock
from app.core.db import execute, fetch_all, fetch_one
from app.core.settings import Settings, get_settings
from app.ingestion.persist import BatchStore
from app.ingestion.schemas import QueuedBatch
from app.main import create_app

from ..contract import check_response


def _server(variable: str, default: str) -> str:
    """The configured server without the name of its database; tests use a database of their own."""
    url = urlsplit(os.environ.get(variable) or default)
    return f"{url.scheme.partition('+')[0]}://{url.netloc}"


SERVER = _server("DATABASE_URL", "postgresql://guardian:guardian@localhost:5443")
DATABASE = "guardian_test"
REDIS_URL = _server("REDIS_URL", "redis://localhost:6383") + "/1"
START = datetime(2026, 1, 14, 12, 0, 30, tzinfo=UTC)  # a Wednesday
BACKEND = Path(__file__).resolve().parents[2]
PASSWORD = "correct horse battery"


async def _recreate_database() -> None:
    connection = await asyncpg.connect(f"{SERVER}/postgres")
    try:
        await connection.execute(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)")
        await connection.execute(f"CREATE DATABASE {DATABASE}")
    finally:
        await connection.close()


@pytest.fixture(scope="session")
def database_url() -> str:
    asyncio.run(_recreate_database())
    url = f"{SERVER}/{DATABASE}"
    os.environ["DATABASE_URL"] = os.environ["DATABASE_URL_DIRECT"] = url
    get_settings.cache_clear()  # importing the tasks has read the settings before
    config = Config(BACKEND / "alembic.ini")
    config.set_main_option("script_location", str(BACKEND / "migrations"))
    command.upgrade(config, "head")
    return url


def make_settings(database_url: str, **changes: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": database_url,
        "redis_url": REDIS_URL,
        "jwt_secret": "test-secret-" + "0" * 32,
        "app_encryption_key": "test-key-" + "0" * 32,
        "demo_mode": True,
        "demo_password": PASSWORD,
        **changes,
    }
    return Settings(**values)


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(START)


@pytest.fixture
async def ctx(database_url: str, clock: FrozenClock) -> AsyncIterator[AppContext]:
    context = AppContext.create(make_settings(database_url), clock, pool_size=5, max_overflow=20)
    async with context.db.begin() as conn:
        await execute(
            conn,
            """TRUNCATE tenant, request_event, platform_minute, dirty_minute, ai_cache, ai_requests, job_run
               CASCADE""",
        )
    await context.redis.flushdb()
    yield context
    await context.close()


@dataclass
class DirectPublisher:
    """Stores batches at once, or keeps them when `hold` is set."""

    store: BatchStore
    hold: bool = False
    batches: list[QueuedBatch] = field(default_factory=list)

    async def publish(self, batch: QueuedBatch) -> None:
        self.batches.append(batch)
        if not self.hold:
            await self.store.persist(batch)


@dataclass
class Account:
    client: httpx.AsyncClient
    token: str
    tenant_id: UUID
    user_id: UUID
    refresh_token: str = ""

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    async def renew(self) -> None:
        """A new access token, after the clock has moved."""
        response = await self.client.post("/api/v1/auth/refresh", json={"refresh_token": self.refresh_token})
        assert response.status_code == 200, response.text
        self.token, self.refresh_token = response.json()["access_token"], response.json()["refresh_token"]

    async def request(self, method: str, path: str, **values: Any) -> httpx.Response:
        return await self.client.request(method, f"/api/v1{path}", headers=self.headers, **values)

    async def get(self, path: str, **params: Any) -> httpx.Response:
        return await self.request("GET", path, params=params)

    async def post(self, path: str, body: Any = None) -> httpx.Response:
        return await self.request("POST", path, json=body)

    async def patch(self, path: str, body: Any) -> httpx.Response:
        return await self.request("PATCH", path, json=body)

    async def delete(self, path: str) -> httpx.Response:
        return await self.request("DELETE", path)


@dataclass
class Service:
    id: UUID
    key: str
    ref: str


@dataclass
class Api:
    ctx: AppContext
    client: httpx.AsyncClient
    publisher: DirectPublisher
    app: Any

    async def signup(self, email: str | None = None) -> Account:
        body = {
            "email": email or f"{uuid4().hex}@example.com",
            "password": PASSWORD,
            "display_name": "Test person",
            "tenant_name": "Test company",
        }
        await self.ctx.redis.flushdb()  # attempts are limited per address
        response = await self.client.post("/api/v1/auth/signup", json=body)
        assert response.status_code == 201, response.text
        return self.account(response.json())

    def account(self, session: dict[str, Any]) -> Account:
        me = session.get("me", session)
        return Account(
            self.client,
            session["access_token"],
            UUID(me["tenant"]["id"]),
            UUID(me["user"]["id"]),
            session["refresh_token"],
        )

    async def service(self, account: Account, name: str = "Billing") -> Service:
        created = await account.post("/services", {"name": name})
        assert created.status_code == 201, created.text
        service = created.json()
        key = await account.post(f"/services/{service['id']}/keys", {"name": "main"})
        assert key.status_code == 201, key.text
        return Service(UUID(service["id"]), key.json()["key"], service["public_ref"])

    async def ingest(self, service: Service, body: dict[str, Any], **headers: str) -> httpx.Response:
        return await self.client.post(
            "/api/v1/ingest", json=body, headers={"X-Ingest-Key": service.key, **headers}
        )


@asynccontextmanager
async def running_api(ctx: AppContext) -> AsyncIterator[Api]:
    publisher = DirectPublisher(BatchStore(ctx.db, ctx.clock))
    app = create_app(ctx.settings, ctx, publisher)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", event_hooks={"response": [check_response]}
        ) as client:
            yield Api(ctx, client, publisher, app)


@pytest.fixture
async def api(ctx: AppContext) -> AsyncIterator[Api]:
    async with running_api(ctx) as value:
        yield value


@pytest.fixture
async def owner(api: Api) -> Account:
    return await api.signup()


@pytest.fixture
async def service(api: Api, owner: Account) -> Service:
    return await api.service(owner)


def event(ts: datetime, **changes: Any) -> dict[str, Any]:
    return {
        "ts": ts.isoformat(),
        "method": "GET",
        "route": "/invoices/{id}",
        "status": 200,
        "latency_ms": 41.7,
        "response_bytes": 1832,
        "client_id": "client-1",
        "ip": "203.0.113.7",
        "credentials_present": True,
        "authenticated": True,
        "owner_id": "owner-1",
        "resource_hash": "a1b2c3d4e5f60718",
        "resource_sequential": False,
        **changes,
    }


def batch(events: list[dict[str, Any]], sent_at: datetime = START, **changes: Any) -> dict[str, Any]:
    return {
        "batch_id": str(uuid4()),
        "sent_at": sent_at.isoformat(),
        "sdk": {"name": "python", "version": "1.0.0"},
        "events": events,
        **changes,
    }


type Rows = Callable[..., Awaitable[list[dict[str, Any]]]]


@pytest.fixture
def rows(ctx: AppContext) -> Rows:
    async def query(sql: str, **params: Any) -> list[dict[str, Any]]:
        async with ctx.db.begin() as conn:
            return [dict(row) for row in await fetch_all(conn, sql, **params)]

    return query


async def one(ctx: AppContext, sql: str, **params: Any) -> dict[str, Any]:
    async with ctx.db.begin() as conn:
        row = await fetch_one(conn, sql, **params)
    assert row is not None
    return dict(row)


async def run_sql(ctx: AppContext, sql: str, **params: Any) -> None:
    async with ctx.db.begin() as conn:
        await execute(conn, sql, **params)
