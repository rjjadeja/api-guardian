"""API process."""

from __future__ import annotations

import asyncio
import signal
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from types import FrameType

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.ai.client import ModelClient
from app.ai.provider import create_provider
from app.auth.router import router as auth_router
from app.context import AppContext
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.problems import UnexpectedErrorMiddleware, register_problem_handlers
from app.core.settings import Settings, get_settings
from app.demo.router import router as demo_router
from app.detection.router import router as detection_router
from app.health import router as health_router
from app.incidents.router import router as incidents_router
from app.ingestion.queue import CeleryPublisher, Publisher
from app.ingestion.router import router as ingestion_router
from app.inventory.router import router as inventory_router
from app.jobs.celery_app import create_celery
from app.metrics.router import router as metrics_router
from app.recommendations.router import router as recommendations_router
from app.services.router import router as services_router
from app.stream.hub import StreamHub
from app.stream.router import router as stream_router
from app.tenants.router import router as tenants_router

ROUTERS = (
    auth_router,
    tenants_router,
    services_router,
    metrics_router,
    stream_router,
    ingestion_router,
    inventory_router,
    detection_router,
    incidents_router,
    recommendations_router,
    demo_router,
)


@contextmanager
def end_streams_on_stop(hub: StreamHub) -> Iterator[None]:
    """End live streams when the stop signal arrives; the server would otherwise wait for them."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    loop = asyncio.get_running_loop()
    previous = signal.getsignal(signal.SIGTERM)

    def stop(number: int, frame: FrameType | None) -> None:
        loop.call_soon_threadsafe(hub.shut_down)
        if callable(previous):
            previous(number, frame)

    signal.signal(signal.SIGTERM, stop)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def create_app(
    settings: Settings | None = None,
    context: AppContext | None = None,
    publisher: Publisher | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        ctx = context or AppContext.create(settings)
        hub = StreamHub(ctx.redis, ctx.clock)
        app.state.context = ctx
        app.state.publisher = publisher or CeleryPublisher(create_celery(settings))
        app.state.model_client = ModelClient(ctx, create_provider(settings))
        app.state.stream_hub = hub
        with end_streams_on_stop(hub):
            yield
        await hub.close()
        if context is None:
            await ctx.close()

    app = FastAPI(
        title="API Guardian",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs",
        openapi_url="/api/v1/openapi.json",
        redoc_url=None,
    )
    app.add_middleware(UnexpectedErrorMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Last-Event-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware)
    register_problem_handlers(app)
    app.include_router(health_router)
    api = APIRouter(prefix="/api/v1")
    for router in ROUTERS:
        api.include_router(router)
    app.include_router(api)
    return app
