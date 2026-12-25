"""Normal traffic of an invoicing API with 24 regular clients.

All randomness is derived from the seed and the minute, so any slice of time can be generated again
without generating what came before it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta

import numpy as np

from .events import (
    ANONYMOUS_IP_BASE,
    CLIENT_NAMES,
    MINUTE_US,
    NONE,
    PROBE_IP,
    Column,
    EventColumns,
    to_us,
)
from .routes import (
    ACTIVE_ROUTES,
    DELETE_INVOICE,
    GET_CUSTOMER,
    GET_INVOICE,
    HEALTH,
    LIST_INVOICES,
    LIST_PAYMENTS,
    LOGIN,
    ROUTES,
    UNMATCHED_INDEX,
)

CLEANUP, EXPORT, SUPPORT, HOURLY, EXPIRED = range(5)
FIRST_PARTNER = 5
CLIENT_COUNT = len(CLIENT_NAMES)
SUPPORT_OWNERS = 400
OVERDISPERSION = 0.10
ERROR_5XX = 0.005
ERROR_4XX = 0.02
_SUCCESS = {"POST": 201, "DELETE": 204}

SUCCESS_STATUS = np.array([_SUCCESS.get(route.method, 200) for route in ROUTES], dtype=np.int32)
HAS_ID = np.array([route.has_id for route in ROUTES])


class Profile:
    """Parameters of one simulated service, drawn once per seed."""

    def __init__(self, seed: int) -> None:
        self.seed = seed
        rng = np.random.default_rng([seed, 1])
        self.peak_rate = rng.uniform(150, 230)
        self.peak_hour = rng.uniform(11, 16)
        self.night_level = rng.uniform(0.25, 0.4)
        self.weekend_level = rng.uniform(0.5, 0.8)

        shares = np.array([route.share for route in ACTIVE_ROUTES])
        weights = rng.lognormal(0.0, 0.6, CLIENT_COUNT)
        weights[:FIRST_PARTNER] *= 0.3
        mix = shares * rng.gamma(4.0, 0.25, (CLIENT_COUNT, len(shares)))
        mix[EXPIRED] = 0
        self.mix = weights[:, None] * mix / mix.sum(axis=1, keepdims=True).clip(1e-9)
        self.mix /= self.mix.sum()
        self._pairs = np.cumsum(self.mix.ravel())

        self.medians = np.array([route.median_ms for route in ROUTES]) * rng.uniform(0.75, 1.35, len(ROUTES))
        self.spreads = np.array([route.spread for route in ROUTES])
        self.owner_counts = rng.integers(1, 5, CLIENT_COUNT)

        self.cleanup_hour = int(rng.integers(1, 5))
        self.cleanup_rate = rng.uniform(6, 12)
        self.export_rate = rng.uniform(12, 20)
        self.support_rate = rng.uniform(2, 4)
        self.hourly_rate = rng.uniform(40, 70)
        self.expired_rate = rng.uniform(7, 10)
        self.login_rate = rng.uniform(2, 5)

    def activity(self, minute: Column) -> Column:
        """Share of the peak rate at each epoch minute, with a daily and a weekly rhythm in UTC."""
        hour = (minute % 1440) / 60
        wave = ((1 + np.cos(2 * np.pi * (hour - self.peak_hour) / 24)) / 2) ** 1.5
        weekday = (minute // 1440 + 3) % 7  # day 0 of the epoch was a Thursday; 0 is Monday
        level = np.where(weekday >= 5, self.weekend_level, 1.0)
        return np.asarray((self.night_level + (1 - self.night_level) * wave) * level)

    def rate(self, minute: Column) -> Column:
        """Expected requests per minute of the regular clients."""
        return np.asarray(self.peak_rate * self.activity(minute))

    def block(self, first_minute: int, minutes: int, rng: np.random.Generator) -> EventColumns:
        """All normal events of `minutes` minutes, in no particular order."""
        minute = np.arange(first_minute, first_minute + minutes, dtype=np.int64)
        activity = self.activity(minute)
        noise = rng.gamma(1 / OVERDISPERSION**2, OVERDISPERSION**2, minutes)
        parts = [
            self._regular(minute, rng.poisson(self.peak_rate * activity * noise), rng),
            self._cleanup(minute, rng),
            self._export(minute, rng),
            self._support(minute, activity, rng),
            self._hourly(minute, rng),
            self._expired(minute, rng),
            self._anonymous(minute, activity, rng),
        ]
        columns = EventColumns.concat(parts)
        self._latency_spikes(columns, first_minute, minutes)
        return columns

    def times(self, minute: Column, counts: Column, rng: np.random.Generator) -> Column:
        starts = np.repeat(minute, counts) * MINUTE_US
        return np.asarray(starts + rng.integers(0, MINUTE_US, len(starts)))

    def latency(self, endpoint: Column, ts: Column, rng: np.random.Generator) -> Column:
        load = 1 + 0.15 * self.activity(ts // MINUTE_US)
        noise = np.exp(self.spreads[endpoint] * rng.standard_normal(len(endpoint)))
        return np.asarray(self.medians[endpoint] * load * noise)

    def owners_of(self, client: Column, rng: np.random.Generator) -> Column:
        return np.asarray(client * 10 + rng.integers(0, self.owner_counts[client]))

    def authenticated_requests(
        self, ts: Column, client: Column, endpoint: Column, rng: np.random.Generator
    ) -> EventColumns:
        """Requests of known clients with the usual share of errors."""
        size = len(ts)
        draw = rng.random(size)
        status = SUCCESS_STATUS[endpoint].copy()
        failed = draw < ERROR_5XX
        status[failed] = rng.choice([500, 502, 503], int(failed.sum()))
        rejected = (draw >= ERROR_5XX) & (draw < ERROR_5XX + ERROR_4XX)
        status[rejected] = rng.choice([404, 422, 400, 409], int(rejected.sum()), p=[0.5, 0.3, 0.1, 0.1])
        expired = (draw >= ERROR_5XX + ERROR_4XX) & (draw < ERROR_5XX + ERROR_4XX + 0.002)
        status[expired] = 401

        with_id = HAS_ID[endpoint]
        resource = np.where(with_id, client * 100_000 + rng.integers(0, 300, size), NONE)
        neighbour = np.where(rng.random(size) < 0.03, 1, 0)
        sequential = np.where(with_id & (rng.random(size) < 0.9), neighbour, NONE)
        return EventColumns.build(
            ts,
            endpoint=endpoint,
            status=status,
            latency=self.latency(endpoint, ts, rng),
            size=rng.integers(200, 6_000, size),
            client=client,
            ip=client,
            authenticated=np.where(expired, 0, 1),
            owner=self.owners_of(client, rng),
            resource=resource,
            sequential=sequential,
        )

    def _regular(self, minute: Column, counts: Column, rng: np.random.Generator) -> EventColumns:
        ts = self.times(minute, counts, rng)
        pair = np.searchsorted(self._pairs, rng.random(len(ts)) * self._pairs[-1], side="right")
        client, endpoint = np.divmod(np.minimum(pair, len(self._pairs) - 1), len(ACTIVE_ROUTES))
        return self.authenticated_requests(ts, client, endpoint, rng)

    def _single(
        self, minute: Column, rate: Column | float, client: int, endpoint: int, rng: np.random.Generator
    ) -> EventColumns:
        ts = self.times(minute, rng.poisson(np.broadcast_to(rate, minute.shape)), rng)
        return self.authenticated_requests(
            ts, np.full(len(ts), client, dtype=np.int64), np.full(len(ts), endpoint, dtype=np.int64), rng
        )

    def _cleanup(self, minute: Column, rng: np.random.Generator) -> EventColumns:
        of_day = minute % 1440
        first = self.cleanup_hour * 60
        rate = np.where((of_day >= first) & (of_day < first + 30), self.cleanup_rate, 0.0)
        events = self._single(minute, rate, CLEANUP, DELETE_INVOICE, rng)
        events.resource = 90_000_000 + rng.integers(0, 1_000_000, len(events))
        return events

    def _export(self, minute: Column, rng: np.random.Generator) -> EventColumns:
        of_hour = minute % 60
        rate = np.where((of_hour >= 10) & (of_hour < 40), self.export_rate, 0.0)
        events = self._single(minute, rate, EXPORT, GET_INVOICE, rng)
        events.resource = 50_000_000 + (events.ts // SEQUENCE_US)
        events.sequential = np.where(rng.random(len(events)) < 0.97, 1, 0).astype(np.int8)
        return events

    def _support(self, minute: Column, activity: Column, rng: np.random.Generator) -> EventColumns:
        events = self._single(minute, self.support_rate * activity, SUPPORT, GET_CUSTOMER, rng)
        events.owner = rng.integers(0, SUPPORT_OWNERS, len(events)) + 1_000
        events.resource = events.owner + 70_000_000
        return events

    def _hourly(self, minute: Column, rng: np.random.Generator) -> EventColumns:
        rate = np.where(minute % 60 < 2, self.hourly_rate, 0.0)
        return self._single(minute, rate, HOURLY, LIST_INVOICES, rng)

    def _expired(self, minute: Column, rng: np.random.Generator) -> EventColumns:
        events = self._single(minute, self.expired_rate, EXPIRED, LIST_PAYMENTS, rng)
        events.status[:] = 401
        events.authenticated[:] = 0
        events.owner[:] = NONE
        return events

    def _anonymous(self, minute: Column, activity: Column, rng: np.random.Generator) -> EventColumns:
        """Health probes, sign ins and requests to addresses that do not exist."""
        probe_ts = self.times(minute, np.full(len(minute), 2), rng)
        login_ts = self.times(minute, rng.poisson(self.login_rate * activity), rng)
        stray_ts = self.times(minute, rng.poisson(0.4, len(minute)), rng)
        ts = np.concatenate([probe_ts, login_ts, stray_ts])
        endpoint = np.repeat([HEALTH, LOGIN, UNMATCHED_INDEX], [len(probe_ts), len(login_ts), len(stray_ts)])
        status = np.repeat([200, 201, 404], [len(probe_ts), len(login_ts), len(stray_ts)])
        status[(endpoint == LOGIN) & (rng.random(len(ts)) < 0.08)] = 401
        addresses = ANONYMOUS_IP_BASE + rng.integers(0, 240, len(ts))
        return EventColumns.build(
            ts,
            endpoint=endpoint,
            status=status,
            latency=self.latency(endpoint, ts, rng),
            size=rng.integers(50, 400, len(ts)),
            ip=np.where(endpoint == HEALTH, PROBE_IP, addresses),
            credentials=False,
            authenticated=NONE,
        )

    def _latency_spikes(self, columns: EventColumns, first_minute: int, minutes: int) -> None:
        """Every few hours one endpoint is slow for less than a minute."""
        for hour in range(first_minute // 60, (first_minute + minutes - 1) // 60 + 1):
            rng = np.random.default_rng([self.seed, 2, hour])
            if rng.random() >= 0.2:
                continue
            endpoint = rng.integers(LIST_INVOICES, len(ACTIVE_ROUTES))
            start = hour * 60 * MINUTE_US + rng.integers(0, 59 * MINUTE_US)
            end = start + rng.integers(20, 46) * (MINUTE_US // 60)
            slow = (columns.endpoint == endpoint) & (columns.ts >= start) & (columns.ts < end)
            columns.latency[slow] *= rng.uniform(2, 4)


SEQUENCE_US = 3 * MINUTE_US // 60


def minute_of(moment: datetime) -> int:
    return to_us(moment) // MINUTE_US


def minute_generator(seed: int, stream: int, minute: int) -> np.random.Generator:
    return np.random.default_rng([seed, stream, minute])


def iter_minutes(start: datetime, end: datetime) -> Iterator[int]:
    last = to_us(end - timedelta(microseconds=1)) // MINUTE_US
    yield from range(minute_of(start), last + 1)
