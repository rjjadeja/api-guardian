"""Rate limits from observed request rates. No input or output."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.detection.histogram import lower_bound, quantile

HEADROOM = 1.5
QUANTILE = 0.995
MIN_LIMIT = 10
MIN_BURST = 5

type Confidence = Literal["LOW", "MEDIUM", "HIGH"]


@dataclass(frozen=True)
class Requirements:
    """Samples and days that a level of confidence needs."""

    minimum: int
    medium: int
    high: int
    clients: int = 1

    def met(self, samples: int, clients: int, days: int) -> bool:
        return samples >= self.minimum and clients >= self.clients and days >= 1

    def confidence(self, samples: int, days: int) -> Confidence:
        if days >= 7 and samples >= self.high:
            return "HIGH"
        return "MEDIUM" if days >= 3 and samples >= self.medium else "LOW"


ENDPOINT_NEEDS = Requirements(minimum=500, medium=1_000, high=5_000, clients=5)
CLIENT_NEEDS = Requirements(minimum=200, medium=500, high=2_000)


@dataclass(frozen=True)
class Limit:
    limit_per_minute: int
    burst: int
    p50_per_minute: float
    p995_per_minute: float
    max_per_minute: float
    affected_client_minutes: int


def nice(value: int) -> int:
    """Round up to a number that people would choose."""
    if value <= 100:
        step = 10
    elif value <= 1_000:
        step = 50
    else:
        step = 100 if value <= 10_000 else 1_000
    return math.ceil(value / step) * step


def limit_for(p995: float) -> tuple[int, int]:
    """Limit per minute and burst for a 99.5th percentile."""
    # The small amount keeps 42 * 1.5 and similar products from being rounded up a step too far.
    limit = max(MIN_LIMIT, nice(math.ceil(p995 * HEADROOM - 1e-9)))
    return limit, max(MIN_BURST, math.ceil(limit / 4))


def from_histogram(histogram: Sequence[int], maximum: int) -> Limit:
    p50 = quantile(histogram, 0.5, maximum) or 0.0
    p995 = quantile(histogram, QUANTILE, maximum) or 0.0
    limit, burst = limit_for(p995)
    affected = sum(count for index, count in enumerate(histogram) if lower_bound(index) >= limit)
    return Limit(limit, burst, p50, p995, float(maximum), affected)


def from_rates(rates: Sequence[tuple[int, int]]) -> Limit:
    """`rates` holds requests per minute and the number of minutes with that rate."""
    ordered = sorted(rates)
    p50, p995 = _percentile(ordered, 0.5), _percentile(ordered, QUANTILE)
    limit, burst = limit_for(p995)
    affected = sum(count for rate, count in ordered if rate > limit)
    return Limit(limit, burst, p50, p995, float(ordered[-1][0]), affected)


def _percentile(ordered: Sequence[tuple[int, int]], q: float) -> float:
    """Linear interpolation between the closest ranks, like `percentile_cont`."""
    position = q * (sum(count for _, count in ordered) - 1)
    lower = _at_rank(ordered, math.floor(position))
    return lower + (_at_rank(ordered, math.ceil(position)) - lower) * (position % 1)


def _at_rank(ordered: Sequence[tuple[int, int]], rank: int) -> float:
    seen = 0
    for rate, count in ordered:
        seen += count
        if rank < seen:
            return float(rate)
    return float(ordered[-1][0])
