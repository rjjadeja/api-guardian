from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict
from datetime import datetime
from itertools import groupby
from typing import Any, Literal
from uuid import UUID

from app.ai.client import ModelClient
from app.auth.dependencies import Principal
from app.context import AppContext
from app.core.db import Conn, Database, Row
from app.core.pagination import PageRequest
from app.core.schemas import EndpointRef
from app.detection.service import subject_out
from app.recommendations import explain, repository
from app.recommendations.arithmetic import (
    CLIENT_NEEDS,
    ENDPOINT_NEEDS,
    HEADROOM,
    Limit,
    Requirements,
    from_histogram,
    from_rates,
)
from app.recommendations.schemas import RecommendationOut, RecommendationPage
from app.services.service import require_service


def _has_enough(row: Row) -> bool:
    return ENDPOINT_NEEDS.met(row["client_minutes"], row["distinct_clients"], row["days"])


async def list_recommendations(
    ctx: AppContext,
    principal: Principal,
    service_id: UUID,
    kind: Literal["ENDPOINT", "CLIENT"] | None,
    paging: PageRequest,
) -> RecommendationPage:
    async with ctx.db.begin() as conn:
        await require_service(conn, principal.tenant_id, service_id)
        total, rows = await repository.list_recommendations(
            conn, service_id, kind, paging.page_size, paging.offset
        )
        endpoints = await repository.endpoint_rates(conn, service_id)
    return RecommendationPage(
        page=paging.page,
        page_size=paging.page_size,
        total=total,
        items=[RecommendationOut.model_validate({**row, "subject": subject_out(row)}) for row in rows],
        insufficient_data=[
            EndpointRef(endpoint_id=row["id"], method=row["method"], route=row["route"])
            for row in endpoints
            if not _has_enough(row)
        ],
    )


def _item(
    kind: str,
    key: str,
    endpoint_id: int | None,
    limit: Limit,
    needs: Requirements,
    samples: int,
    clients: int,
    days: int,
    now: datetime,
) -> dict[str, Any]:
    item = {
        "subject_kind": kind,
        "subject_key": key,
        "endpoint_id": endpoint_id,
        **asdict(limit),
        "headroom": HEADROOM,
        "client_minutes": samples,
        "distinct_clients": clients,
        "days_covered": days,
        "confidence": needs.confidence(samples, days),
        "explanation_source": "TEMPLATE",
        "computed_at": now,
    }
    return {**item, "explanation": explain.template(item)}


async def _compute(conn: Conn, service_id: UUID, now: datetime) -> list[dict[str, Any]]:
    return [
        *_endpoint_items(await repository.endpoint_rates(conn, service_id), now),
        *_client_items(await repository.client_rates(conn, service_id), now),
    ]


def _endpoint_items(rows: Sequence[Row], now: datetime) -> Iterator[dict[str, Any]]:
    for row in rows:
        if _has_enough(row):
            limit = from_histogram(row["rate_hist"], row["max_rate"])
            samples, clients, days = row["client_minutes"], row["distinct_clients"], row["days"]
            yield _item(
                "ENDPOINT", str(row["id"]), row["id"], limit, ENDPOINT_NEEDS, samples, clients, days, now
            )


def _client_items(rows: Sequence[Row], now: datetime) -> Iterator[dict[str, Any]]:
    for key, group in groupby(rows, key=lambda row: row["actor_key"]):
        own = list(group)
        rates = [(row["rate"], row["minutes"]) for row in own]
        samples, days = sum(minutes for _, minutes in rates), own[0]["days"]
        if CLIENT_NEEDS.met(samples, 1, days):
            yield _item("CLIENT", key, None, from_rates(rates), CLIENT_NEEDS, samples, 1, days, now)


def _numbers(item: Mapping[str, Any] | Row) -> tuple[Any, ...]:
    return tuple(item[name] for name in explain.NUMBERS)


async def recompute(
    db: Database, client: ModelClient, tenant_id: UUID, service_id: UUID, now: datetime
) -> int:
    """Refresh the recommendations of a service. The model is asked only when numbers changed."""
    async with db.begin() as conn:
        items = await _compute(conn, service_id, now)
        before = {
            (row["subject_kind"], row["subject_key"]): row
            for row in await repository.stored(conn, service_id)
        }
    changed = False
    for item in items:
        old = before.get((item["subject_kind"], item["subject_key"]))
        if old is not None and _numbers(old) == _numbers(item):
            item |= {name: old[name] for name in ("explanation", "explanation_source")}
        else:
            changed = True
    if changed and client.provider is not None:
        for number, text in (await explain.explanations(client, tenant_id, items)).items():
            items[number] |= {"explanation": text, "explanation_source": "LLM"}
    async with db.begin() as conn:
        await repository.replace(conn, service_id, items)
    return len(items)
