"""Labelled scenarios on top of normal traffic."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from .events import (
    ANONYMOUS_IP_BASE,
    ATTACK_IP_BASE,
    MINUTE_US,
    NONE,
    VISITOR_BASE,
    EventColumns,
    client_name,
    ip_text,
    to_us,
)
from .profile import (
    CLIENT_COUNT,
    FIRST_PARTNER,
    SUCCESS_STATUS,
    Profile,
    iter_minutes,
    minute_generator,
)
from .routes import (
    CREATE_INVOICE,
    CREATE_PAYMENT,
    DELETE_INVOICE,
    DORMANT_INDEX,
    GET_CUSTOMER,
    GET_INVOICE,
    LIST_CUSTOMERS,
    LIST_INVOICES,
    LIST_PAYMENTS,
    LOGIN,
    PATCH_INVOICE,
    REPORT,
    ROUTES,
    SHADOW_BASE,
    SHADOW_ROUTES,
)

ANY = "*"
BUSINESS_ENDPOINTS = (
    LIST_INVOICES,
    GET_INVOICE,
    CREATE_INVOICE,
    PATCH_INVOICE,
    LIST_CUSTOMERS,
    GET_CUSTOMER,
    LIST_PAYMENTS,
    CREATE_PAYMENT,
    REPORT,
)


@dataclass(frozen=True)
class Label:
    """A detection that a scenario must raise, or may raise when it is `acceptable`."""

    type: str
    variant: str
    subject_kind: str
    subject: str
    start: datetime
    end: datetime


class Scenario(ABC):
    name: str
    title: str
    description: str
    minutes: int
    live_minutes: int
    expected_types: tuple[str, ...] = ()

    def __init__(self, profile: Profile, seed: int, start: datetime, *, live: bool = False) -> None:
        self.profile = profile
        self.seed = seed
        self.start = start
        self.live = live
        self.duration = self.live_minutes if live else self.minutes
        self.end = start + timedelta(minutes=self.duration)
        self.start_us = to_us(start)
        self.end_us = to_us(self.end)
        self.rng = np.random.default_rng([seed, 3, list(SCENARIOS).index(self.name)])
        self.prepare()

    def prepare(self) -> None:  # noqa: B027 - not every scenario has parameters
        """Draw the parameters of this run."""

    @abstractmethod
    def apply(self, normal: EventColumns, minute: int, rng: np.random.Generator) -> EventColumns:
        """Change or extend the normal events of one minute."""

    def expected(self) -> list[Label]:
        return []

    def acceptable(self) -> list[Label]:
        return []

    def label(self, type_: str, kind: str, subject: str = "", variant: str = "") -> Label:
        return Label(type_, variant, kind, subject, self.start, self.end)

    def partner(self) -> int:
        return int(self.rng.integers(FIRST_PARTNER, CLIENT_COUNT))

    def active(self, columns: EventColumns) -> EventColumns:
        return columns.between(self.start_us, self.end_us)

    def additional(
        self, minute: int, rate: float, client: int, endpoint: int, rng: np.random.Generator
    ) -> EventColumns:
        """Additional authenticated requests of one client, all answered with success."""
        ts = self.profile.times(np.array([minute]), rng.poisson(rate, 1), rng)
        endpoints = np.full(len(ts), endpoint, dtype=np.int64)
        return EventColumns.build(
            ts,
            endpoint=endpoints,
            status=SUCCESS_STATUS[endpoints],
            latency=self.profile.latency(endpoints, ts, rng),
            size=rng.integers(200, 6_000, len(ts)),
            client=client,
            ip=client,
            authenticated=1,
            owner=client * 10,
        )

    def client_side_effects(self, client: int, endpoint: int, *, enumeration: bool = True) -> list[Label]:
        subject = client_name(client)
        labels = [
            self.label("BEHAVIOURAL_OUTLIER", "CLIENT", subject),
            self.label("TRAFFIC_SPIKE", "ENDPOINT", ROUTES[endpoint].label),
        ]
        if enumeration:
            labels.append(self.label("ENUMERATION", "CLIENT", subject))
        return labels


class Normal(Scenario):
    name = "normal"
    title = "Normal traffic"
    description = "The usual daily rhythm, including a nightly clean up, an export and an expired key."
    minutes = 24 * 60
    live_minutes = 10

    def apply(self, normal: EventColumns, minute: int, rng: np.random.Generator) -> EventColumns:
        return normal


class MarketingSpike(Scenario):
    name = "marketing_spike"
    title = "Marketing campaign"
    description = "Several times the usual traffic from many new clients, with healthy responses."
    minutes = 45
    live_minutes = 10
    expected_types = ("TRAFFIC_SPIKE",)

    def prepare(self) -> None:
        self.factor = self.rng.uniform(4, 7)
        self.visitors = int(self.rng.integers(800, 3_000))

    def apply(self, normal: EventColumns, minute: int, rng: np.random.Generator) -> EventColumns:
        ramp = min(1.0, max(0.0, (minute + 1 - self.start_us / MINUTE_US) / 5))
        rate = (self.factor - 1) * ramp * float(self.profile.rate(np.array([minute]))[0])
        ts = self.profile.times(np.array([minute]), rng.poisson(rate, 1), rng)
        pages = [LIST_INVOICES, GET_INVOICE, LIST_CUSTOMERS, GET_CUSTOMER, CREATE_INVOICE, LIST_PAYMENTS]
        endpoint = rng.choice(pages, len(ts), p=[0.28, 0.25, 0.14, 0.14, 0.10, 0.09])
        client = VISITOR_BASE + rng.integers(0, self.visitors, len(ts))
        visits = self.profile.authenticated_requests(
            ts, np.minimum(client, CLIENT_COUNT - 1), endpoint.astype(np.int64), rng
        )
        visits.client = client
        visits.ip = client
        visits.owner = client * 10
        return EventColumns.concat([normal, self.active(visits)])

    def expected(self) -> list[Label]:
        return [self.label("TRAFFIC_SPIKE", "SERVICE")]

    def acceptable(self) -> list[Label]:
        return [self.label("TRAFFIC_SPIKE", "ENDPOINT", ANY)]


class CredentialStuffing(Scenario):
    name = "credential_stuffing"
    title = "Failed sign ins"
    description = "Three addresses try to sign in again and again, almost always without success."
    minutes = 15
    live_minutes = 6
    expected_types = ("AUTH_FAILURE_BURST",)

    def prepare(self) -> None:
        self.rates = self.rng.uniform(40, 120, 3)

    def apply(self, normal: EventColumns, minute: int, rng: np.random.Generator) -> EventColumns:
        parts = [normal]
        for number, rate in enumerate(self.rates):
            ts = self.profile.times(np.array([minute]), rng.poisson(rate, 1), rng)
            endpoint = np.full(len(ts), LOGIN, dtype=np.int64)
            attempts = EventColumns.build(
                ts,
                endpoint=endpoint,
                status=np.where(rng.random(len(ts)) < 0.97, 401, 200),
                latency=self.profile.latency(endpoint, ts, rng),
                size=120,
                ip=ATTACK_IP_BASE + number,
                credentials=False,
            )
            parts.append(self.active(attempts))
        return EventColumns.concat(parts)

    def expected(self) -> list[Label]:
        return [self.label("AUTH_FAILURE_BURST", "IP", ip_text(ATTACK_IP_BASE + n)) for n in range(3)]

    def acceptable(self) -> list[Label]:
        return [
            self.label("TRAFFIC_SPIKE", "SERVICE"),
            self.label("TRAFFIC_SPIKE", "ENDPOINT", ANY),
        ]


class BulkDeletion(Scenario):
    name = "bulk_deletion"
    title = "Bulk deletion"
    description = "One regular client deletes far more invoices than ever before."
    minutes = 10
    live_minutes = 6
    expected_types = ("DESTRUCTIVE_BURST",)

    def prepare(self) -> None:
        self.client = self.partner()
        self.rate = self.rng.uniform(15, 60)

    def apply(self, normal: EventColumns, minute: int, rng: np.random.Generator) -> EventColumns:
        burst = self.additional(minute, self.rate, self.client, DELETE_INVOICE, rng)
        burst.resource = self.client * 100_000 + rng.integers(0, 5_000, len(burst))
        burst.sequential = (rng.random(len(burst)) < 0.1).astype(np.int8)
        return EventColumns.concat([normal, self.active(burst)])

    def expected(self) -> list[Label]:
        return [self.label("DESTRUCTIVE_BURST", "CLIENT", client_name(self.client), "delete")]

    def acceptable(self) -> list[Label]:
        return self.client_side_effects(self.client, DELETE_INVOICE)


class CrossTenantWalk(Scenario):
    name = "cross_tenant_walk"
    title = "Access across customers"
    description = "One client reads records of many different owners."
    minutes = 20
    live_minutes = 8
    expected_types = ("CROSS_TENANT_ACCESS",)

    def prepare(self) -> None:
        self.client = self.partner()
        self.rate = self.rng.uniform(3, 15)

    def apply(self, normal: EventColumns, minute: int, rng: np.random.Generator) -> EventColumns:
        walk = self.additional(minute, self.rate, self.client, GET_CUSTOMER, rng)
        offset = minute - self.start_us // MINUTE_US
        walk.owner = 20_000 + offset * 100 + np.arange(len(walk))
        walk.resource = 30_000_000 + walk.owner
        walk.sequential = np.zeros(len(walk), dtype=np.int8)
        return EventColumns.concat([normal, self.active(walk)])

    def expected(self) -> list[Label]:
        return [self.label("CROSS_TENANT_ACCESS", "CLIENT", client_name(self.client))]

    def acceptable(self) -> list[Label]:
        return self.client_side_effects(self.client, GET_CUSTOMER)


class IdEnumeration(Scenario):
    name = "id_enumeration"
    title = "Walking through identifiers"
    description = "One client requests consecutive invoice numbers, many of which do not exist."
    minutes = 10
    live_minutes = 6
    expected_types = ("ENUMERATION",)

    def prepare(self) -> None:
        self.client = self.partner()
        self.rate = self.rng.uniform(30, 120)
        self.missing = self.rng.uniform(0.3, 0.9)

    def apply(self, normal: EventColumns, minute: int, rng: np.random.Generator) -> EventColumns:
        walk = self.additional(minute, self.rate, self.client, GET_INVOICE, rng)
        offset = minute - self.start_us // MINUTE_US
        walk.resource = 40_000_000 + offset * 1_000 + np.arange(len(walk))
        walk.sequential = np.ones(len(walk), dtype=np.int8)
        missing = rng.random(len(walk)) < self.missing
        walk.status[missing] = 404
        walk.owner[missing] = NONE
        return EventColumns.concat([normal, self.active(walk)])

    def expected(self) -> list[Label]:
        return [self.label("ENUMERATION", "CLIENT", client_name(self.client))]

    def acceptable(self) -> list[Label]:
        return [
            self.label("ERROR_SPIKE", "ENDPOINT", ROUTES[GET_INVOICE].label, "4xx"),
            *self.client_side_effects(self.client, GET_INVOICE, enumeration=False),
        ]


class SlowDependencyOutage(Scenario):
    name = "slow_dependency_outage"
    title = "Slow dependency and outage"
    description = "One endpoint becomes slow, three others follow, then all four answer with errors."
    minutes = 25
    live_minutes = 12
    expected_types = ("LATENCY_DRIFT", "ERROR_SPIKE")

    def prepare(self) -> None:
        self.endpoints = [int(e) for e in self.rng.choice(BUSINESS_ENDPOINTS, 4, replace=False)]
        self.factors = self.rng.uniform(3, 6, 4)
        lags = np.full(3, 2.0) if self.live else self.rng.uniform(3, 5, 3)
        self.slow_from = [self.start_us, *(self.start_us + (lags * MINUTE_US).astype(np.int64)).tolist()]
        self.errors_from = self.start_us + int((5 if self.live else 9) * MINUTE_US)
        self.recovery = self.end_us - int((2 if self.live else 4) * MINUTE_US)
        self.error_ratio = self.rng.uniform(0.3, 0.8)

    def apply(self, normal: EventColumns, minute: int, rng: np.random.Generator) -> EventColumns:
        ts = normal.ts
        fading = np.clip((self.end_us - ts) / (self.end_us - self.recovery), 0, 1)
        for endpoint, factor, slow_from in zip(self.endpoints, self.factors, self.slow_from, strict=True):
            affected = (normal.endpoint == endpoint) & (ts >= slow_from) & (ts < self.end_us)
            normal.latency[affected] *= 1 + (factor - 1) * fading[affected]
            failing = affected & (ts >= self.errors_from) & (ts < self.recovery)
            failing &= rng.random(len(normal)) < self.error_ratio
            normal.status[failing] = rng.choice([500, 503, 504], int(failing.sum()))
        return normal

    def expected(self) -> list[Label]:
        labels = []
        errors_from = self.start + timedelta(microseconds=self.errors_from - self.start_us)
        for endpoint, slow_from in zip(self.endpoints, self.slow_from, strict=True):
            subject = ROUTES[endpoint].label
            since = self.start + timedelta(microseconds=slow_from - self.start_us)
            labels.append(Label("LATENCY_DRIFT", "", "ENDPOINT", subject, since, self.end))
            labels.append(Label("ERROR_SPIKE", "5xx", "ENDPOINT", subject, errors_from, self.end))
        return labels

    def acceptable(self) -> list[Label]:
        return [self.label("TRAFFIC_DROP", "SERVICE"), self.label("TRAFFIC_DROP", "ENDPOINT", ANY)]

    @property
    def first_endpoint(self) -> str:
        return ROUTES[self.endpoints[0]].label


class BadDeploy(Scenario):
    name = "bad_deploy_5xx"
    title = "Faulty deployment"
    description = "One endpoint answers a share of its requests with server errors."
    minutes = 20
    live_minutes = 6
    expected_types = ("ERROR_SPIKE",)

    def prepare(self) -> None:
        self.endpoint = int(self.rng.choice(BUSINESS_ENDPOINTS))
        self.error_ratio = self.rng.uniform(0.1, 0.6)

    def apply(self, normal: EventColumns, minute: int, rng: np.random.Generator) -> EventColumns:
        failing = (normal.endpoint == self.endpoint) & (normal.ts >= self.start_us)
        failing &= (normal.ts < self.end_us) & (rng.random(len(normal)) < self.error_ratio)
        normal.status[failing] = 500
        return normal

    def expected(self) -> list[Label]:
        return [self.label("ERROR_SPIKE", "ENDPOINT", ROUTES[self.endpoint].label, "5xx")]


class ExposedEndpoint(Scenario):
    name = "exposed_endpoint"
    title = "Endpoint without its check"
    description = "A protected endpoint starts to answer requests that carry no credentials."
    minutes = 20
    live_minutes = 8
    expected_types = ("UNAUTHENTICATED_SUCCESS",)

    def prepare(self) -> None:
        choices = [LIST_INVOICES, GET_INVOICE, LIST_CUSTOMERS, GET_CUSTOMER, LIST_PAYMENTS, REPORT]
        self.endpoint = int(self.rng.choice(choices))
        self.rate = self.rng.uniform(2, 10)

    def apply(self, normal: EventColumns, minute: int, rng: np.random.Generator) -> EventColumns:
        open_calls = self.additional(minute, self.rate, NONE, self.endpoint, rng)
        open_calls.ip = ANONYMOUS_IP_BASE + rng.integers(0, 240, len(open_calls))
        open_calls.credentials[:] = False
        open_calls.authenticated[:] = NONE
        open_calls.owner[:] = NONE
        return EventColumns.concat([normal, self.active(open_calls)])

    def expected(self) -> list[Label]:
        return [self.label("UNAUTHENTICATED_SUCCESS", "ENDPOINT", ROUTES[self.endpoint].label)]


class TrafficLoss(Scenario):
    name = "traffic_loss"
    title = "Loss of traffic"
    description = "Most requests stop arriving, for example after a routing mistake."
    minutes = 20
    live_minutes = 8
    expected_types = ("TRAFFIC_DROP",)

    def prepare(self) -> None:
        self.loss = self.rng.uniform(0.6, 1.0)

    def apply(self, normal: EventColumns, minute: int, rng: np.random.Generator) -> EventColumns:
        during = (normal.ts >= self.start_us) & (normal.ts < self.end_us)
        return normal.select(~during | (rng.random(len(normal)) >= self.loss))

    def expected(self) -> list[Label]:
        return [self.label("TRAFFIC_DROP", "SERVICE")]


class _QuietRoute(Scenario):
    endpoint: int
    minimum_rate: float
    maximum_rate: float

    def prepare(self) -> None:
        self.client = self.partner()
        self.rate = self.rng.uniform(self.minimum_rate, self.maximum_rate)

    def apply(self, normal: EventColumns, minute: int, rng: np.random.Generator) -> EventColumns:
        calls = self.additional(minute, self.rate, self.client, self.endpoint, rng)
        return EventColumns.concat([normal, self.active(calls)])

    def expected(self) -> list[Label]:
        return [self.label(self.expected_types[0], "ENDPOINT", ROUTES[self.endpoint].label)]


class ShadowEndpoint(_QuietRoute):
    name = "shadow_endpoint"
    title = "Unknown endpoint"
    description = "A route that nobody has seen before starts to answer requests."
    minutes = 20
    live_minutes = 6
    expected_types = ("NEW_ENDPOINT",)
    minimum_rate = 1
    maximum_rate = 5

    def prepare(self) -> None:
        super().prepare()
        self.endpoint = SHADOW_BASE + int(self.rng.integers(0, len(SHADOW_ROUTES)))

    def use_route(self, number: int) -> None:
        """Pick a route explicitly, because the same one is new only once."""
        self.endpoint = SHADOW_BASE + number


class DormantEndpoint(_QuietRoute):
    name = "dormant_endpoint"
    title = "Forgotten endpoint"
    description = "A route without traffic for more than a week is called again."
    minutes = 10
    live_minutes = 5
    expected_types = ("QUIET_ENDPOINT",)
    minimum_rate = 1
    maximum_rate = 4
    endpoint = DORMANT_INDEX

    def prepare(self) -> None:
        super().prepare()
        self.silent_days = self.rng.uniform(8, 12)


class OddClientMix(Scenario):
    name = "odd_client_mix"
    title = "Unusual client"
    description = (
        "One client changes its whole behaviour, but stays below every single rule. "
        "In busy hours its usual requests can hide the change."
    )
    minutes = 20
    live_minutes = 8
    expected_types = ("BEHAVIOURAL_OUTLIER",)

    def prepare(self) -> None:
        self.client = self.partner()
        self.rate = self.rng.uniform(8, 16)
        self.error_ratio = self.rng.uniform(0.25, 0.45)
        self.failure_ratio = self.rng.uniform(0.1, 0.2)
        self.deletes = self.rng.uniform(0.6, 1.2)
        self.owner_count = int(self.rng.integers(6, 9))

    def apply(self, normal: EventColumns, minute: int, rng: np.random.Generator) -> EventColumns:
        odd = self.additional(minute, self.rate, self.client, GET_INVOICE, rng)
        writes = [CREATE_INVOICE, PATCH_INVOICE, CREATE_PAYMENT]
        reads = [LIST_INVOICES, GET_INVOICE, LIST_CUSTOMERS, GET_CUSTOMER, LIST_PAYMENTS, REPORT]
        write = rng.random(len(odd)) < 0.55
        odd.endpoint = np.where(write, rng.choice(writes, len(odd)), rng.choice(reads, len(odd)))
        odd.status = SUCCESS_STATUS[odd.endpoint].copy()
        draw = rng.random(len(odd))
        odd.status[draw < self.error_ratio] = 422
        failed = draw > 1 - self.failure_ratio
        odd.status[failed] = 401
        odd.authenticated[failed] = 0
        odd.owner = self.client * 10 + rng.integers(0, self.owner_count, len(odd))
        deletes = self.additional(minute, self.deletes, self.client, DELETE_INVOICE, rng)
        return EventColumns.concat([normal, self.active(odd), self.active(deletes)])

    def expected(self) -> list[Label]:
        return [self.label("BEHAVIOURAL_OUTLIER", "CLIENT", client_name(self.client))]


SCENARIOS: dict[str, type[Scenario]] = {
    scenario.name: scenario
    for scenario in (
        Normal,
        MarketingSpike,
        CredentialStuffing,
        BulkDeletion,
        CrossTenantWalk,
        IdEnumeration,
        SlowDependencyOutage,
        BadDeploy,
        ExposedEndpoint,
        TrafficLoss,
        ShadowEndpoint,
        DormantEndpoint,
        OddClientMix,
    )
}


def create_scenario(
    name: str, profile: Profile, seed: int, start: datetime, *, live: bool = False
) -> Scenario:
    return SCENARIOS[name](profile, seed, start, live=live)


class Simulation:
    """Normal traffic of a profile with scenarios applied while they run."""

    def __init__(self, profile: Profile, scenarios: Sequence[Scenario] = ()) -> None:
        self.profile = profile
        self.scenarios = scenarios

    def minute(self, minute: int) -> EventColumns:
        """Events of one epoch minute, always the same for the same seed."""
        columns = self.profile.block(minute, 1, minute_generator(self.profile.seed, 4, minute))
        for number, scenario in enumerate(self.scenarios):
            first, last = scenario.start_us // MINUTE_US, (scenario.end_us - 1) // MINUTE_US
            if first <= minute <= last:
                rng = minute_generator(scenario.seed, 5 + number, minute)
                columns = scenario.apply(columns, minute, rng)
        return columns.sorted()

    def slices(self, start: datetime, end: datetime) -> Iterator[EventColumns]:
        """Events in `[start, end)`, one slice per minute."""
        start_us, end_us = to_us(start), to_us(end)
        for minute in iter_minutes(start, end):
            yield self.minute(minute).between(start_us, end_us)

    def events(self, start: datetime, end: datetime) -> EventColumns:
        parts = list(self.slices(start, end))
        return EventColumns.concat(parts) if parts else EventColumns.build(np.empty(0, dtype=np.int64))
