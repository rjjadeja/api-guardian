"""Hand over of accepted batches to the worker."""

from __future__ import annotations

import asyncio
from typing import Protocol

from celery import Celery

from app.core.redis import QUEUE_KEY
from app.ingestion.schemas import QueuedBatch

PERSIST_TASK = "persist_batch"
PUBLISH_TIMEOUT_SECONDS = 2.0


class Publisher(Protocol):
    async def publish(self, batch: QueuedBatch) -> None:
        """Queue the batch or raise an exception."""


class CeleryPublisher:
    def __init__(self, celery: Celery) -> None:
        self._celery = celery

    async def publish(self, batch: QueuedBatch) -> None:
        await asyncio.wait_for(asyncio.to_thread(self._send, batch), PUBLISH_TIMEOUT_SECONDS)

    def _send(self, batch: QueuedBatch) -> None:
        self._celery.send_task(
            PERSIST_TASK,
            args=[batch.model_dump(mode="json")],
            queue=QUEUE_KEY,
            compression="gzip",
            retry=False,
        )
