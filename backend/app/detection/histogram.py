"""Latency histograms with 64 geometric buckets that can be added and read as percentiles."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

BUCKETS = 64


def bucket_index(value: float) -> int:
    return min(BUCKETS - 1, max(0, math.ceil(4 * math.log2(max(value, 1.0)) - 1e-9)))


def merge(histograms: Iterable[Sequence[int]]) -> list[int]:
    total = [0] * BUCKETS
    for histogram in histograms:
        for index, count in enumerate(histogram):
            total[index] += count
    return total


def quantile(histogram: Sequence[int], q: float, maximum: float) -> float | None:
    """Value at quantile `q`, or None for an empty histogram."""
    total = sum(histogram)
    if total == 0:
        return None
    rank = q * total
    before = 0
    for index, count in enumerate(histogram):
        if count and before + count >= rank:
            share = max(0.0, (rank - before) / count)
            if index == 0:
                return min(maximum, share)
            lower, upper = 2 ** ((index - 1) / 4), 2 ** (index / 4)
            return float(min(maximum, lower * (upper / lower) ** share))
        before += count
    return maximum


def lower_bound(index: int) -> float:
    return 0.0 if index == 0 else float(2 ** ((index - 1) / 4))


def sum_sql(column: str) -> str:
    """SQL expression that adds the histograms of a group of rows."""
    return "ARRAY[" + ", ".join(f"sum({column}[{i}])::int" for i in range(1, BUCKETS + 1)) + "]"
