"""Minute rollups, computed event by event or from whole columns.

Both follow the definitions of the platform database, so the evaluation sees what the platform would see.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from .events import (
    MINUTE_US,
    NONE,
    Column,
    EventColumns,
    client_name,
    from_us,
    ip_text,
    owner_key,
    owner_name,
    resource_hash,
    resource_key,
    to_us,
)
from .profile import Profile, minute_of
from .routes import ROUTES

BUCKETS = 64
MAX_KEYS = 200
MAX_RESOURCES = 300
MIN_ROUTE_RESOURCES = 5
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def histogram_index(value: float) -> int:
    return min(63, max(0, math.ceil(4 * math.log2(max(value, 1.0)) - 1e-9)))


@dataclass
class MetricRow:
    minute: datetime
    endpoint_id: int
    request_count: int
    count_2xx: int
    count_3xx: int
    count_4xx: int
    count_5xx: int
    count_401: int
    count_403: int
    count_404: int
    auth_failure_count: int
    auth_success_count: int
    no_credential_count: int
    unauth_success_count: int
    latency_sum_ms: float
    latency_max_ms: float
    latency_p50_ms: float
    latency_p95_ms: float
    latency_p99_ms: float
    latency_hist: list[int]
    response_bytes_sum: int


@dataclass
class ClientRow:
    minute: datetime
    actor_kind: str
    actor_key: str
    request_count: int = 0
    success_count: int = 0
    error_count: int = 0
    auth_failure_count: int = 0
    write_count: int = 0
    delete_count: int = 0
    sensitive_write_count: int = 0
    sensitive_delete_count: int = 0
    distinct_endpoints: int = 0
    endpoint_ids: list[int] = field(default_factory=list)
    distinct_owners: int = 0
    owner_keys: list[int] = field(default_factory=list)
    distinct_resources: int = 0
    seq_true: int = 0
    seq_evaluated: int = 0


@dataclass
class ClientRouteRow:
    minute: datetime
    actor_kind: str
    actor_key: str
    endpoint_id: int
    request_count: int
    distinct_resources: int
    resource_keys: list[int]
    not_found_count: int
    seq_true: int
    seq_evaluated: int


@dataclass
class Rollups:
    metrics: list[MetricRow] = field(default_factory=list)
    clients: list[ClientRow] = field(default_factory=list)
    client_routes: list[ClientRouteRow] = field(default_factory=list)


def is_auth_failure(event: Mapping[str, Any]) -> bool:
    return event["authenticated"] is False or event["status"] == 401


def actors_of(event: Mapping[str, Any]) -> Iterator[tuple[str, str]]:
    if event["client_id"] is not None:
        yield "CLIENT", event["client_id"]
    if event["ip"] is not None and (event["client_id"] is None or is_auth_failure(event)):
        yield "IP", event["ip"]


def aggregate(
    events: Iterable[Mapping[str, Any]],
    endpoint_ids: Mapping[tuple[str, str], int],
    sensitive: Collection[int] = (),
) -> Rollups:
    """Aggregate ingestion events into minute rows, ordered by their keys."""
    by_endpoint: dict[tuple[datetime, int], list[Mapping[str, Any]]] = defaultdict(list)
    by_actor: dict[tuple[datetime, str, str], dict[int, list[Mapping[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for event in events:
        minute = event["ts"].replace(second=0, microsecond=0)
        endpoint_id = endpoint_ids[event["method"], event["route"]]
        by_endpoint[minute, endpoint_id].append(event)
        for kind, key in actors_of(event):
            by_actor[minute, kind, key][endpoint_id].append(event)

    result = Rollups()
    for (minute, endpoint_id), group in sorted(by_endpoint.items()):
        result.metrics.append(_metric_row(minute, endpoint_id, group))
    for (minute, kind, key), routes in sorted(by_actor.items()):
        client, route_rows = _client_rows(minute, kind, key, routes, sensitive)
        result.clients.append(client)
        result.client_routes.extend(route_rows)
    return result


def _metric_row(minute: datetime, endpoint_id: int, group: list[Mapping[str, Any]]) -> MetricRow:
    # The database column is a 4 byte real.
    latency = np.array([event["latency_ms"] for event in group], dtype=np.float32).astype(np.float64)
    p50, p95, p99 = np.percentile(latency, (50, 95, 99)).tolist()
    hist = [0] * BUCKETS
    for value in latency.tolist():
        hist[histogram_index(value)] += 1
    row = MetricRow(
        minute, endpoint_id, len(group), 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        float(latency.sum()), float(latency.max()), p50, p95, p99, hist, 0,
    )  # fmt: skip
    for event in group:
        status = event["status"]
        success = 200 <= status < 300
        row.count_2xx += success
        row.count_3xx += 300 <= status < 400
        row.count_4xx += 400 <= status < 500
        row.count_5xx += status >= 500
        row.count_401 += status == 401
        row.count_403 += status == 403
        row.count_404 += status == 404
        row.auth_failure_count += is_auth_failure(event)
        row.auth_success_count += event["authenticated"] is True and success
        row.no_credential_count += not event["credentials_present"]
        row.unauth_success_count += not event["credentials_present"] and success
        row.response_bytes_sum += event["response_bytes"] or 0
    return row


def _client_rows(
    minute: datetime,
    kind: str,
    key: str,
    routes: Mapping[int, list[Mapping[str, Any]]],
    sensitive: Collection[int],
) -> tuple[ClientRow, list[ClientRouteRow]]:
    client = ClientRow(minute, kind, key)
    owners: set[int] = set()
    route_rows = []
    for endpoint_id, group in sorted(routes.items()):
        resources = {resource_key(e["resource_hash"]) for e in group if e["resource_hash"] is not None}
        seq_true = sum(e["resource_sequential"] is True for e in group)
        seq_evaluated = sum(e["resource_sequential"] is not None for e in group)
        for event in group:
            status = event["status"]
            client.success_count += 200 <= status < 300
            client.error_count += status >= 400 and status != 401
            client.auth_failure_count += is_auth_failure(event)
            if event["owner_id"] is not None:
                owners.add(owner_key(event["owner_id"]))
        method = group[0]["method"]
        if method in WRITE_METHODS:
            client.write_count += len(group)
            client.sensitive_write_count += len(group) if endpoint_id in sensitive else 0
        if method == "DELETE":
            client.delete_count += len(group)
            client.sensitive_delete_count += len(group) if endpoint_id in sensitive else 0
        client.request_count += len(group)
        client.seq_true += seq_true
        client.seq_evaluated += seq_evaluated
        client.distinct_resources = max(client.distinct_resources, len(resources))
        if len(resources) >= MIN_ROUTE_RESOURCES:
            missing = sum(e["status"] == 404 for e in group)
            keys = sorted(resources)[:MAX_RESOURCES]
            route_rows.append(
                ClientRouteRow(
                    minute,
                    kind,
                    key,
                    endpoint_id,
                    len(group),
                    len(resources),
                    keys,
                    missing,
                    seq_true,
                    seq_evaluated,
                )
            )
    client.distinct_endpoints = len(routes)
    client.endpoint_ids = sorted(routes)[:MAX_KEYS]
    client.distinct_owners = len(owners)
    client.owner_keys = sorted(owners)[:MAX_KEYS]
    return client, route_rows


@dataclass
class MetricFrame:
    """Rows per bucket and route; every field is an array with one entry per row."""

    start: Column  # epoch minute
    endpoint: Column
    counts: dict[str, Column]
    percentiles: Column  # p50, p95, p99
    hist: Column


@dataclass
class ClientFrame:
    start: Column
    is_ip: Column
    actor: Column
    counts: dict[str, Column]
    endpoint_values: tuple[Column, Column]  # row number, value
    owner_values: tuple[Column, Column]


@dataclass
class RouteFrame:
    start: Column
    is_ip: Column
    actor: Column
    endpoint: Column
    counts: dict[str, Column]
    resource_values: tuple[Column, Column]


@dataclass
class RollupFrame:
    minutes: int
    metrics: MetricFrame
    clients: ClientFrame
    routes: RouteFrame


_IS_WRITE = np.array([route.method in WRITE_METHODS for route in ROUTES])
_IS_DELETE = np.array([route.method == "DELETE" for route in ROUTES])
_IS_SENSITIVE = np.array([route.sensitive for route in ROUTES])


def _groups(*keys: Column) -> tuple[Column, Column]:
    """Return the index of the first member of each group and the group number of each member."""
    combined = np.zeros(len(keys[0]), dtype=np.int64)
    for key in keys:
        low = int(key.min()) if len(key) else 0
        span = int(key.max()) - low + 1 if len(key) else 1
        combined = combined * span + (key - low)
    _, first, inverse = np.unique(combined, return_index=True, return_inverse=True)
    return first, inverse


def _distinct(group: Column, value: Column) -> tuple[Column, Column]:
    """Distinct (group, value) pairs without missing values, ordered by group and value."""
    present = value != NONE
    first, _ = _groups(group[present], value[present])
    return group[present][first], value[present][first]


def _percentiles(group: Column, values: Column, size: int) -> Column:
    ordered = values[np.lexsort((values, group))]
    counts = np.bincount(group, minlength=size)
    offsets = np.concatenate([[0], np.cumsum(counts)[:-1]])
    result = np.empty((size, 3))
    for column, quantile in enumerate((0.5, 0.95, 0.99)):
        position = quantile * (counts - 1)
        low = np.floor(position).astype(np.int64)
        high = np.minimum(low + 1, counts - 1)
        part = position - low
        result[:, column] = ordered[offsets + low] * (1 - part) + ordered[offsets + high] * part
    return result


def summarise(columns: EventColumns, minutes: int = 1) -> RollupFrame:
    """Aggregate columns into buckets of `minutes` minutes that are aligned to the clock."""
    start = columns.ts // (minutes * MINUTE_US) * minutes
    metrics = _summarise_endpoints(columns, start)
    failure = (columns.authenticated == 0) | (columns.status == 401)
    has_client = columns.client != NONE
    by_ip = (columns.ip != NONE) & (~has_client | failure)
    rows = np.concatenate([np.flatnonzero(has_client), np.flatnonzero(by_ip)])
    is_ip = np.repeat([0, 1], [int(has_client.sum()), int(by_ip.sum())])
    actor = np.where(is_ip == 1, columns.ip[rows], columns.client[rows])
    events, failed = columns.select(rows), failure[rows]
    routes, per_client = _summarise_routes(events, start[rows], is_ip, actor)
    clients = _summarise_clients(events, start[rows], is_ip, actor, failed, per_client)
    return RollupFrame(minutes, metrics, clients, routes)


def _summarise_endpoints(columns: EventColumns, start: Column) -> MetricFrame:
    first, group = _groups(start, columns.endpoint)
    size = len(first)
    status = columns.status
    success = (status >= 200) & (status < 300)
    failure = (columns.authenticated == 0) | (status == 401)

    def total(weights: Column) -> Column:
        return np.bincount(group, weights=weights, minlength=size)

    masks = {
        "count_2xx": success,
        "count_3xx": (status >= 300) & (status < 400),
        "count_4xx": (status >= 400) & (status < 500),
        "count_5xx": status >= 500,
        "count_401": status == 401,
        "count_403": status == 403,
        "count_404": status == 404,
        "auth_failure_count": failure,
        "auth_success_count": (columns.authenticated == 1) & success,
        "no_credential_count": ~columns.credentials,
        "unauth_success_count": ~columns.credentials & success,
    }
    counts: dict[str, Column] = {"request_count": np.bincount(group, minlength=size)}
    counts |= {name: total(mask).astype(np.int64) for name, mask in masks.items()}
    counts["latency_sum_ms"] = total(columns.latency)
    counts["response_bytes_sum"] = total(columns.size).astype(np.int64)
    maximum = np.zeros(size)
    np.maximum.at(maximum, group, columns.latency)
    counts["latency_max_ms"] = maximum
    buckets = np.clip(np.ceil(4 * np.log2(np.maximum(columns.latency, 1)) - 1e-9), 0, 63).astype(np.int64)
    hist = np.bincount(group * BUCKETS + buckets, minlength=size * BUCKETS).reshape(size, BUCKETS)
    percentiles = _percentiles(group, columns.latency, size)
    return MetricFrame(start[first], columns.endpoint[first], counts, percentiles, hist)


def _summarise_routes(
    events: EventColumns, start: Column, is_ip: Column, actor: Column
) -> tuple[RouteFrame, Column]:
    """Rows per actor and route, and for each event the distinct resources of its route row."""
    first, group = _groups(start, is_ip, actor, events.endpoint)
    size = len(first)
    resource_rows, resources = _distinct(group, events.resource)
    distinct = np.bincount(resource_rows, minlength=size)
    counts = {
        "request_count": np.bincount(group, minlength=size),
        "distinct_resources": distinct,
        "not_found_count": np.bincount(group, weights=events.status == 404, minlength=size).astype(np.int64),
        "seq_true": np.bincount(group, weights=events.sequential == 1, minlength=size).astype(np.int64),
        "seq_evaluated": np.bincount(group, weights=events.sequential != NONE, minlength=size).astype(
            np.int64
        ),
    }
    frame = RouteFrame(
        start[first], is_ip[first], actor[first], events.endpoint[first], counts, (resource_rows, resources)
    )
    return frame, distinct[group]


def _summarise_clients(
    events: EventColumns,
    start: Column,
    is_ip: Column,
    actor: Column,
    failed: Column,
    route_resources: Column,
) -> ClientFrame:
    first, group = _groups(start, is_ip, actor)
    size = len(first)
    status, endpoint = events.status, events.endpoint
    masks = {
        "success_count": (status >= 200) & (status < 300),
        "error_count": (status >= 400) & (status != 401),
        "auth_failure_count": failed,
        "write_count": _IS_WRITE[endpoint],
        "delete_count": _IS_DELETE[endpoint],
        "sensitive_write_count": _IS_WRITE[endpoint] & _IS_SENSITIVE[endpoint],
        "sensitive_delete_count": _IS_DELETE[endpoint] & _IS_SENSITIVE[endpoint],
        "seq_true": events.sequential == 1,
        "seq_evaluated": events.sequential != NONE,
    }
    counts = {"request_count": np.bincount(group, minlength=size)}
    for name, mask in masks.items():
        counts[name] = np.bincount(group, weights=mask, minlength=size).astype(np.int64)
    endpoint_values = _distinct(group, endpoint.astype(np.int64))
    owner_values = _distinct(group, events.owner)
    counts["distinct_endpoints"] = np.bincount(endpoint_values[0], minlength=size)
    counts["distinct_owners"] = np.bincount(owner_values[0], minlength=size)
    resources = np.zeros(size, dtype=np.int64)
    np.maximum.at(resources, group, route_resources)
    counts["distinct_resources"] = resources
    return ClientFrame(start[first], is_ip[first], actor[first], counts, endpoint_values, owner_values)


def _lists(values: tuple[Column, Column], size: int) -> list[list[int]]:
    rows, items = values
    return [part.tolist() for part in np.split(items, np.searchsorted(rows, np.arange(1, size)))]


def _actor(is_ip: int, actor: int) -> tuple[str, str]:
    return ("IP", ip_text(actor)) if is_ip else ("CLIENT", client_name(actor))


def frame_rows(frame: RollupFrame, endpoint_ids: Mapping[int, int]) -> Rollups:
    """Turn the arrays of a frame into rows. `endpoint_ids` maps route numbers to stored ids."""
    result = Rollups()
    metrics = frame.metrics
    names = list(metrics.counts)
    columns = [metrics.counts[name].tolist() for name in names]
    for i, (start, route) in enumerate(zip(metrics.start.tolist(), metrics.endpoint.tolist(), strict=True)):
        p50, p95, p99 = metrics.percentiles[i].tolist()
        values = {name: column[i] for name, column in zip(names, columns, strict=True)}
        result.metrics.append(
            MetricRow(
                minute=from_us(start * MINUTE_US),
                endpoint_id=endpoint_ids[route],
                latency_p50_ms=p50,
                latency_p95_ms=p95,
                latency_p99_ms=p99,
                latency_hist=metrics.hist[i].tolist(),
                **values,
            )
        )
    clients = frame.clients
    size = len(clients.start)
    owners = _lists(clients.owner_values, size)
    endpoints = _lists(clients.endpoint_values, size)
    names = list(clients.counts)
    columns = [clients.counts[name].tolist() for name in names]
    actors = zip(clients.start.tolist(), clients.is_ip.tolist(), clients.actor.tolist(), strict=True)
    for i, (start, is_ip, actor) in enumerate(actors):
        kind, key = _actor(is_ip, actor)
        result.clients.append(
            ClientRow(
                from_us(start * MINUTE_US),
                kind,
                key,
                endpoint_ids=sorted(endpoint_ids[route] for route in endpoints[i])[:MAX_KEYS],
                owner_keys=sorted(owner_key(owner_name(owner)) for owner in owners[i])[:MAX_KEYS],
                **{name: column[i] for name, column in zip(names, columns, strict=True)},
            )
        )
    routes = frame.routes
    resources = _lists(routes.resource_values, len(routes.start))
    for i in np.flatnonzero(routes.counts["distinct_resources"] >= MIN_ROUTE_RESOURCES).tolist():
        kind, key = _actor(int(routes.is_ip[i]), int(routes.actor[i]))
        result.client_routes.append(
            ClientRouteRow(
                minute=from_us(int(routes.start[i]) * MINUTE_US),
                actor_kind=kind,
                actor_key=key,
                endpoint_id=endpoint_ids[int(routes.endpoint[i])],
                resource_keys=sorted(resource_key(resource_hash(r)) for r in resources[i])[:MAX_RESOURCES],
                **{name: int(column[i]) for name, column in routes.counts.items()},
            )
        )
    return result


def history(profile: Profile, start: datetime, end: datetime, hours: int = 24) -> Iterator[EventColumns]:
    """Normal traffic for long periods, drawn in large blocks from the distributions of `Profile`.

    The individual events differ from those of `Simulation`, their statistics do not.
    """
    moment = start
    while moment < end:
        stop = min(end, moment + timedelta(hours=hours))
        first, last = minute_of(moment), minute_of(stop)
        rng = np.random.default_rng([profile.seed, 6, first])
        yield profile.block(first, last - first, rng).between(to_us(moment), to_us(stop))
        moment = stop


def rollups(profile: Profile, start: datetime, end: datetime, minutes: int = 1) -> Iterator[RollupFrame]:
    """Rollups of normal traffic, one frame per day."""
    for block in history(profile, start, end):
        yield summarise(block, minutes)
