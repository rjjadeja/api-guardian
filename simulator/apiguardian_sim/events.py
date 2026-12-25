"""Request events as columns, and their conversion to the ingestion format."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, Self

import numpy as np
from numpy.typing import NDArray

from .routes import ROUTES

type Column = NDArray[Any]

NONE = -1
SECOND_US = 1_000_000
MINUTE_US = 60 * SECOND_US

VISITOR_BASE = 1_000
ANONYMOUS_IP_BASE = 200_000
ATTACK_IP_BASE = 300_000
PROBE_IP = 299_999

CLIENT_NAMES = (
    "nightly-cleanup",
    "export-job",
    "support-desk",
    "hourly-sync",
    "legacy-integration",
    *(f"partner-{number:02d}" for number in range(1, 20)),
)


def client_name(index: int) -> str:
    return CLIENT_NAMES[index] if index < VISITOR_BASE else f"visitor-{index - VISITOR_BASE}"


def ip_text(index: int) -> str:
    """Addresses come from the ranges reserved for documentation and benchmarks."""
    if index >= ATTACK_IP_BASE:
        return f"198.51.100.{10 + index - ATTACK_IP_BASE}"
    if index == PROBE_IP:
        return "192.0.2.250"
    if index >= ANONYMOUS_IP_BASE:
        return f"192.0.2.{1 + (index - ANONYMOUS_IP_BASE) % 240}"
    if index >= VISITOR_BASE:
        offset = index - VISITOR_BASE
        return f"198.18.{(offset >> 8) & 255}.{offset & 255}"
    return f"203.0.113.{10 + index}"


@lru_cache(maxsize=65_536)
def owner_name(index: int) -> str:
    return f"acct-{index:05d}"


@lru_cache(maxsize=65_536)
def resource_hash(index: int) -> str:
    return hashlib.sha256(f"resource:{index}".encode()).hexdigest()[:16]


def signed64(raw: bytes) -> int:
    return int.from_bytes(raw[:8], "big", signed=True)


@lru_cache(maxsize=65_536)
def owner_key(owner_id: str) -> int:
    """First 64 bits of SHA-256(owner id) as a signed integer, as the platform stores it."""
    return signed64(hashlib.sha256(owner_id.encode()).digest())


@lru_cache(maxsize=65_536)
def resource_key(resource: str) -> int:
    return signed64(bytes.fromhex(resource))


def to_us(moment: datetime) -> int:
    delta = moment - datetime(1970, 1, 1, tzinfo=UTC)
    return (delta.days * 86_400 + delta.seconds) * SECOND_US + delta.microseconds


def from_us(value: int) -> datetime:
    seconds, micros = divmod(value, SECOND_US)
    return datetime.fromtimestamp(seconds, UTC).replace(microsecond=micros)


@dataclass
class EventColumns:
    """One array per attribute. `NONE` stands for a missing value."""

    ts: Column
    endpoint: Column
    status: Column
    latency: Column
    size: Column
    client: Column
    ip: Column
    credentials: Column
    authenticated: Column
    owner: Column
    resource: Column
    sequential: Column

    def __len__(self) -> int:
        return len(self.ts)

    @classmethod
    def build(cls, ts: Column, **values: Column | int | float | bool) -> Self:
        """Create columns from arrays or constants; attributes not given are missing."""
        defaults: dict[str, tuple[Any, type]] = {
            "endpoint": (0, np.int32),
            "status": (200, np.int32),
            "latency": (1.0, np.float64),
            "size": (0, np.int64),
            "client": (NONE, np.int64),
            "ip": (NONE, np.int64),
            "credentials": (True, np.bool_),
            "authenticated": (NONE, np.int8),
            "owner": (NONE, np.int64),
            "resource": (NONE, np.int64),
            "sequential": (NONE, np.int8),
        }
        columns: dict[str, Column] = {
            name: np.array(np.broadcast_to(values.get(name, default), ts.shape), dtype=kind)
            for name, (default, kind) in defaults.items()
        }
        return cls(ts=np.asarray(ts, dtype=np.int64), **columns)

    @classmethod
    def concat(cls, parts: Sequence[Self]) -> Self:
        return cls(**{f.name: np.concatenate([getattr(part, f.name) for part in parts]) for f in fields(cls)})

    def select(self, index: Column) -> Self:
        return type(self)(**{f.name: getattr(self, f.name)[index] for f in fields(self)})

    def sorted(self) -> Self:
        return self.select(np.argsort(self.ts, kind="stable"))

    def between(self, start_us: int, end_us: int) -> Self:
        return self.select((self.ts >= start_us) & (self.ts < end_us))


def iter_events(columns: EventColumns) -> Iterator[dict[str, Any]]:
    """Yield events in the format of the ingestion endpoint, with `ts` as a datetime."""
    lists = [getattr(columns, f.name).tolist() for f in fields(columns)]
    for ts, endpoint, status, latency, size, client, ip, cred, auth, owner, resource, seq in zip(
        *lists, strict=True
    ):
        route = ROUTES[endpoint]
        yield {
            "ts": from_us(ts),
            "method": route.method,
            "route": route.path,
            "status": status,
            "latency_ms": round(latency, 3),
            "response_bytes": size,
            "client_id": None if client == NONE else client_name(client),
            "ip": None if ip == NONE else ip_text(ip),
            "credentials_present": cred,
            "authenticated": None if auth == NONE else bool(auth),
            "owner_id": None if owner == NONE else owner_name(owner),
            "resource_hash": None if resource == NONE else resource_hash(resource),
            "resource_sequential": None if seq == NONE else bool(seq),
        }
