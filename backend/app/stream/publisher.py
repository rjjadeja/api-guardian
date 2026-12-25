"""Messages from the worker, and from triage, to connected dashboards."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from pydantic import TypeAdapter

from app.context import AppContext
from app.core.db import Row
from app.core.redis import REDIS_ERRORS, stream_key
from app.metrics import repository as metrics
from app.metrics.health import percentiles, service_state
from app.metrics.service import learning_of

logger = logging.getLogger(__name__)

MAX_MESSAGES = 200
EXPIRY_SECONDS = 3_600
_JSON = TypeAdapter(Any)


class StreamPublisher:
    """Reads committed rows and publishes them. A lost message is repaired by the next reload."""

    def __init__(self, ctx: AppContext) -> None:
        self._ctx = ctx

    async def detections(self, service_id: UUID, actions: Mapping[UUID, str]) -> None:
        from app.detection.repository import detections_by_id  # noqa: PLC0415 - detection publishes here
        from app.detection.service import detection_out  # noqa: PLC0415

        if not actions:
            return
        async with self._ctx.db.begin() as conn:
            rows = await detections_by_id(conn, list(actions))
        for row in rows:
            data = {"action": actions[row["id"]], "detection": detection_out(row)}
            await self._send(service_id, "detection", data)

    async def incidents(self, service_id: UUID, actions: Mapping[UUID, str]) -> None:
        from app.incidents.repository import incidents_by_id  # noqa: PLC0415
        from app.incidents.service import incident_out  # noqa: PLC0415

        if not actions:
            return
        async with self._ctx.db.begin() as conn:
            rows = await incidents_by_id(conn, list(actions))
        for row in rows:
            data = {"action": actions[row["id"]], "incident": incident_out(row)}
            await self._send(service_id, "incident", data)

    async def metrics(self, service_id: UUID) -> None:
        async with self._ctx.db.begin() as conn:
            row = await metrics.newest_minute(conn, service_id)
        if row is None:
            return
        data = {
            "minute": row["minute"],
            "request_count": row["request_count"],
            "error_count": row["error_count"],
            "count_4xx": row["count_4xx"],
            **percentiles(row["latency_hist"], row["latency_max_ms"]).model_dump(),
        }
        await self._send(service_id, "metrics", data)

    async def status(self, service: Row) -> None:
        async with self._ctx.db.begin() as conn:
            learning = await learning_of(self._ctx, conn, service)
        state = service_state(service["first_event_at"], service["last_event_at"], self._ctx.clock.now())
        await self._send(service["id"], "status", {"learning": learning, "state": state})

    async def _send(self, service_id: UUID, event: str, data: Mapping[str, Any]) -> None:
        key = stream_key(str(service_id))
        fields: dict[Any, Any] = {"event": event, "data": _JSON.dump_json(data).decode()}
        try:
            async with self._ctx.redis.pipeline(transaction=False) as pipe:
                pipe.xadd(key, fields, maxlen=MAX_MESSAGES, approximate=True)
                pipe.expire(key, EXPIRY_SECONDS)
                await pipe.execute()
        except REDIS_ERRORS as error:
            logger.warning("live message lost", extra={"error": type(error).__name__})
