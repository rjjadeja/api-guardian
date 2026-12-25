"""Return the demo service to a known state with fresh synthetic history."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from apiguardian_sim.profile import Profile
from apiguardian_sim.rollups import frame_rows, history, summarise
from apiguardian_sim.routes import DORMANT, ROUTES

from app.ai.client import ModelClient
from app.context import AppContext
from app.core.clock import MINUTE, floor_minute
from app.core.db import Conn, copy_rows, execute, lock
from app.demo.constants import LOCK, SERVICE_ID, TENANT_ID
from app.demo.history import HISTORY_DAYS, HISTORY_ROUTES, History, baselines, generate
from app.demo.rollups import delete_rollups, write_rollups
from app.demo.scenarios import demo_profile
from app.demo.traffic import endpoint_ids, set_generated_until
from app.detection.baseline_jobs import save_model
from app.detection.baseline_repository import save_baselines
from app.detection.outlier_model import TrainedModel, train
from app.recommendations.service import recompute

logger = logging.getLogger(__name__)

CHART_HOURS = 24
BLOCK_HOURS = 6
LEARNED_AGO = timedelta(days=13)
DORMANT_FOR = timedelta(days=9)
EPOCH_DAY = date(1970, 1, 1)
# Incidents first: the remaining detections are few, and reports go with their incident.
_CLEARED = (
    "incident", "detection", "detector_threshold", "simulator_run", "endpoint_client_rate_day", "baseline",
    "model_artifact", "rate_limit_recommendation", "dirty_minute", "ingest_batch",
)  # fmt: skip


async def reset(ctx: AppContext, client: ModelClient) -> None:
    profile = demo_profile()
    end = floor_minute(ctx.clock.now())
    async with ctx.db.begin() as conn:
        await _write_endpoints(conn, end)
        ids = await endpoint_ids(conn)
    data = generate(profile, end, ids)
    model = train(data.training)
    async with ctx.db.begin() as conn:
        await lock(conn, LOCK)
        await lock(conn, f"detect:{SERVICE_ID}")
        await _clear(conn, end)
        await _write_history(conn, profile, data, end, ids)
        await _write_models(conn, ctx, data, model, end)
        await _finish(conn, end)
        await set_generated_until(ctx, end)
    await recompute(ctx.db, client, TENANT_ID, SERVICE_ID, end)
    logger.info("demo service reset")


async def _write_endpoints(conn: Conn, end: datetime) -> None:
    """Create or restore the endpoints of the simulated API and remove those that scenarios added."""
    known = [*(ROUTES[number] for number in HISTORY_ROUTES), DORMANT]
    await execute(
        conn,
        """DELETE FROM endpoint e WHERE e.service_id = :service_id AND NOT EXISTS (
             SELECT 1 FROM unnest(CAST(:methods AS text[]), CAST(:routes AS text[])) AS k(method, route)
             WHERE k.method = e.method AND k.route = e.route)""",
        service_id=SERVICE_ID,
        methods=[route.method for route in known],
        routes=[route.path for route in known],
    )
    for route in known:
        seen = end - DORMANT_FOR if route is DORMANT else end
        open_since = end - timedelta(days=HISTORY_DAYS) if route.public else None
        await execute(
            conn,
            """INSERT INTO endpoint (service_id, method, route, first_seen_at, last_seen_at, is_sensitive,
                 is_documented, is_public, auth_expectation, unauth_success_seen, first_unauth_success_at,
                 last_unauth_success_at)
               VALUES (:service_id, :method, :route, :first_seen, :last_seen, :sensitive, :documented,
                 :public, :expectation, :public, :first_open, :last_open)
               ON CONFLICT (service_id, method, route) DO UPDATE SET
                 first_seen_at = EXCLUDED.first_seen_at, last_seen_at = EXCLUDED.last_seen_at,
                 quiet_since = NULL, resumed_at = NULL, is_sensitive = EXCLUDED.is_sensitive,
                 is_documented = EXCLUDED.is_documented, is_public = EXCLUDED.is_public,
                 auth_expectation = EXCLUDED.auth_expectation,
                 unauth_success_seen = EXCLUDED.unauth_success_seen,
                 first_unauth_success_at = EXCLUDED.first_unauth_success_at,
                 last_unauth_success_at = EXCLUDED.last_unauth_success_at""",
            service_id=SERVICE_ID,
            method=route.method,
            route=route.path,
            first_seen=end - timedelta(days=HISTORY_DAYS),
            last_seen=seen,
            sensitive=route.sensitive,
            documented=route is not DORMANT and not route.path.startswith("__"),
            public=route.public,
            expectation=_expectation(route.path, public=route.public),
            first_open=open_since,
            last_open=end if route.public else None,
        )


def _expectation(path: str, *, public: bool) -> str:
    if public:
        return "OPEN"
    return "UNKNOWN" if path.startswith("__") else "REQUIRED"


async def _clear(conn: Conn, end: datetime) -> None:
    for table in _CLEARED:
        await execute(conn, f"DELETE FROM {table} WHERE service_id = :id", id=SERVICE_ID)
    await delete_rollups(conn)
    # Traffic of the current minute is generated again.
    await execute(
        conn, "DELETE FROM request_event WHERE service_id = :id AND ts >= :end", id=SERVICE_ID, end=end
    )


async def _write_history(
    conn: Conn, profile: Profile, data: History, end: datetime, ids: dict[int, int]
) -> None:
    for block in history(profile, end - timedelta(hours=CHART_HOURS), end, BLOCK_HOURS):
        await write_rollups(conn, frame_rows(summarise(block), ids))
    await copy_rows(
        conn,
        "endpoint_client_rate_day",
        ("service_id", "day", "endpoint_id", "client_minutes", "distinct_clients", "max_rate", "rate_hist"),
        [
            (
                SERVICE_ID,
                EPOCH_DAY + timedelta(days=day),
                ids[route],
                int(sample.hist.sum()),
                len(sample.clients),
                sample.max_rate,
                sample.hist.tolist(),
            )
            for (day, route), sample in sorted(data.rates.items())
        ],
    )


async def _write_models(
    conn: Conn, ctx: AppContext, data: History, model: TrainedModel | None, end: datetime
) -> None:
    await save_baselines(conn, SERVICE_ID, baselines(data), end, seeded=True)
    if model is not None:
        await save_model(conn, SERVICE_ID, model, end, ctx.settings.app_encryption_key.get_secret_value())


async def _finish(conn: Conn, end: datetime) -> None:
    await execute(
        conn,
        """UPDATE service SET first_event_at = :first, last_event_at = :end, learning_completed_at = :learned,
             detection_watermark = :watermark, reeval_from = NULL WHERE id = :id""",
        id=SERVICE_ID,
        first=end - timedelta(days=HISTORY_DAYS),
        end=end,
        learned=end - LEARNED_AGO,
        watermark=end - MINUTE,
    )
    await execute(conn, "UPDATE tenant SET demo_reset_at = :end WHERE id = :id", id=TENANT_ID, end=end)
    # Also after the first setup, so that the daily job does not repeat it at once.
    await execute(
        conn,
        """INSERT INTO job_run (name, last_success_at) VALUES ('demo_reset', :end)
           ON CONFLICT (name) DO UPDATE SET last_success_at = EXCLUDED.last_success_at""",
        end=end,
    )
