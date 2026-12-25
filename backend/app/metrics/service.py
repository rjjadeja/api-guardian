from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.auth.dependencies import Principal
from app.context import AppContext
from app.core.clock import MINUTE, floor_minute
from app.core.db import Conn, Row
from app.core.problems import ProblemError, not_found
from app.core.schemas import Severity
from app.metrics import repository
from app.metrics.health import (
    WINDOW_MINUTES,
    EndpointWindow,
    percentiles,
    service_state,
    summarise,
)
from app.metrics.schemas import (
    EndpointHealth,
    HealthSummary,
    Learning,
    MetricPoint,
    MetricSeries,
    ServiceHealth,
)
from app.services import repository as services

LEARNING_REQUESTS = 1_000
LEARNING_MINUTES = 60
STEPS = (60, 300, 900, 3600)
DEFAULT_POINTS = 360
MAX_POINTS = 1_500
MAX_RANGE = timedelta(days=14)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
ENDPOINTS_SHOWN = 20


def health_window(ctx: AppContext) -> tuple[datetime, datetime]:
    """The last five complete minutes whose rollup is certain to have run."""
    end = floor_minute(ctx.clock.now() - timedelta(seconds=ctx.settings.detection_grace_seconds))
    return end - WINDOW_MINUTES * MINUTE, end


async def learning_of(ctx: AppContext, conn: Conn, service: Row) -> Learning:
    first = service["first_event_at"]
    completed = service["learning_completed_at"]
    seen = LEARNING_REQUESTS
    if completed is None:
        seen = 0
        if first is not None:
            progress = await repository.learning_progress(conn, service["id"])
            seen = min(LEARNING_REQUESTS, progress["requests"])
    return Learning(
        complete=completed is not None,
        completed_at=completed,
        first_event_at=first,
        estimated_completion_at=(
            first + timedelta(hours=ctx.settings.learning_hours) if first and completed is None else None
        ),
        requests_seen=seen,
        requests_needed=LEARNING_REQUESTS,
    )


async def health_summaries(ctx: AppContext, conn: Conn, rows: Sequence[Row]) -> dict[UUID, HealthSummary]:
    """Current health per service. Each row needs the columns of `services.repository`."""
    start, end = health_window(ctx)
    windows: dict[UUID, list[EndpointWindow]] = {row["id"]: [] for row in rows}
    for item in await repository.endpoint_windows(conn, list(windows), start, end):
        windows[item["service_id"]].append(_window(item))
    now = ctx.clock.now()
    return {
        row["id"]: summarise(
            service_state(row["first_event_at"], row["last_event_at"], now),
            windows[row["id"]],
            _severity(row["incident_severity"]),
        )[0]
        for row in rows
    }


async def service_health(ctx: AppContext, principal: Principal, service_id: UUID) -> ServiceHealth:
    start, end = health_window(ctx)
    async with ctx.db.begin() as conn:
        service = await services.get_service(conn, principal.tenant_id, service_id)
        if service is None:
            raise not_found("The service")
        rows = await repository.endpoint_windows(conn, [service_id], start, end)
        learning = await learning_of(ctx, conn, service)
    windows = [_window(row) for row in rows]
    state = service_state(service["first_event_at"], service["last_event_at"], ctx.clock.now())
    summary, latency, parts = summarise(state, windows, _severity(service["incident_severity"]))
    return ServiceHealth(
        service_id=service_id,
        window_start=start,
        window_end=end,
        summary=summary,
        latency=latency,
        penalties=parts,
        learning=learning,
        endpoints=[
            EndpointHealth.model_validate(
                {
                    "endpoint_id": window.endpoint_id,
                    "method": window.method,
                    "route": window.route,
                    "requests_per_minute": window.request_count / WINDOW_MINUTES,
                    "error_ratio": window.count_5xx / window.request_count,
                    "latency": percentiles(window.latency_hist, window.latency_max_ms),
                }
            )
            for window in windows[:ENDPOINTS_SHOWN]
        ],
    )


async def metric_series(
    ctx: AppContext,
    principal: Principal,
    service_id: UUID,
    endpoint_id: int | None,
    start: datetime | None,
    end: datetime | None,
    step: int | None,
) -> MetricSeries:
    now = ctx.clock.now()
    to = end or now
    since = start or to - timedelta(hours=1)
    seconds = check_range(since, to, step, now)
    width = timedelta(seconds=seconds)
    first = EPOCH + (since - EPOCH) // width * width
    last = EPOCH - (EPOCH - to) // width * width
    async with ctx.db.begin() as conn:
        if await services.get_service(conn, principal.tenant_id, service_id) is None:
            raise not_found("The service")
        if endpoint_id is not None and not await services.owns_endpoint(conn, service_id, endpoint_id):
            raise not_found("The endpoint")
        rows = await repository.series(conn, service_id, endpoint_id, first, last, width)
        covered = await repository.covered_minutes(conn, service_id, first, last, width)
    by_bucket = {row["bucket"]: row for row in rows}
    complete_until = floor_minute(now)
    points = []
    bucket = first
    while bucket < last:
        elapsed = max(0, (min(bucket + width, complete_until) - bucket) // MINUTE)
        is_covered = bucket <= now and covered.get(bucket, 0) >= elapsed
        points.append(_point(bucket, is_covered, by_bucket.get(bucket)))
        bucket += width
    return MetricSeries(
        service_id=service_id, endpoint_id=endpoint_id, from_=first, to=last, step=seconds, points=points
    )


def check_range(start: datetime, end: datetime, step: int | None, now: datetime) -> int:
    """Validate the requested range and return the bucket size in seconds."""
    if start >= end:
        raise _invalid("from", "must be before to")
    if end > now + timedelta(days=1):
        raise _invalid("to", "must not be more than one day in the future")
    if end - start > MAX_RANGE:
        raise _invalid("from", "the range must not exceed 14 days")
    length = (end - start).total_seconds()
    if step is None:
        return next((s for s in STEPS if length / s <= DEFAULT_POINTS), STEPS[-1])
    if length / step > MAX_POINTS:
        raise _invalid("step", f"gives more than {MAX_POINTS} points for this range")
    return step


def _invalid(field: str, message: str) -> ProblemError:
    return ProblemError(
        "validation-error", "One or more fields are invalid.", errors=[{"field": field, "message": message}]
    )


def _point(bucket: datetime, covered: bool, row: Row | None) -> MetricPoint:
    if row is None:
        return MetricPoint(ts=bucket, covered=covered)
    latency = percentiles(row["latency_hist"], row["latency_max_ms"])
    counts = {name: row[name] for name in MetricPoint.model_fields if name.startswith(("count_", "auth_"))}
    return MetricPoint(
        ts=bucket, covered=covered, request_count=row["request_count"], **counts, **latency.model_dump()
    )


def _severity(value: str | None) -> Severity | None:
    return Severity(value) if value else None


def _window(row: Row) -> EndpointWindow:
    return EndpointWindow(
        endpoint_id=row["endpoint_id"],
        method=row["method"],
        route=row["route"],
        request_count=row["request_count"],
        count_5xx=row["count_5xx"],
        latency_hist=row["latency_hist"],
        latency_max_ms=row["latency_max_ms"],
        baseline_ln_p95=row["baseline_ln_p95"],
    )
