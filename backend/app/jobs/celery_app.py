"""Celery configuration shared by the API, which only sends, and the worker."""

from __future__ import annotations

from datetime import timedelta

from celery import Celery

from app.core.redis import QUEUE_KEY
from app.core.settings import Settings

VISIBILITY_TIMEOUT = 180
DEFAULT_QUEUE = "default"
# Below the limits of the pool, so that a task normally ends in an orderly way.
TASK_SECONDS = 55.0
MAINTENANCE_SECONDS = 150.0


def _every(seconds: int, task: str) -> dict[str, object]:
    # A message that was not started within its interval is obsolete.
    return {"task": task, "schedule": timedelta(seconds=seconds), "options": {"expires": seconds}}


def create_celery(settings: Settings) -> Celery:
    app = Celery("api_guardian", broker=settings.redis_url.get_secret_value())
    schedule = {
        "rollup": _every(10, "rollup_dirty"),
        "detect": _every(15, "detect_due"),
        "maintenance": _every(300, "maintenance_tick"),
    }
    if settings.demo_mode:
        schedule["demo"] = _every(10, "demo_tick")
    app.conf.update(
        beat_schedule=schedule,
        beat_schedule_filename=None,
        beat_scheduler="celery.beat:Scheduler",
        broker_connection_retry_on_startup=True,
        broker_connection_timeout=2,
        broker_transport_options={"visibility_timeout": VISIBILITY_TIMEOUT, "socket_connect_timeout": 2},
        broker_pool_limit=2,
        result_backend=None,
        task_acks_late=True,
        task_default_queue=DEFAULT_QUEUE,
        task_ignore_result=True,
        task_publish_retry=False,
        task_reject_on_worker_lost=True,
        task_routes={"persist_batch": {"queue": QUEUE_KEY}},
        task_serializer="json",
        accept_content=["json"],
        task_soft_time_limit=60,
        task_time_limit=90,
        timezone="UTC",
        worker_enable_remote_control=False,
        worker_hijack_root_logger=False,
        worker_prefetch_multiplier=1,
        worker_send_task_events=False,
    )
    return app
