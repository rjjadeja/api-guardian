"""Robust z scores with a floor for the spread, so a perfectly steady baseline stays usable."""

from __future__ import annotations

import math

MAD_TO_SIGMA = 1.4826
LIMIT = 100.0


def sigma_count(median: float, mad: float) -> float:
    return max(MAD_TO_SIGMA * mad, math.sqrt(max(median, 1.0)), 0.10 * median)


def sigma_ratio(median: float, mad: float, requests: int) -> float:
    p = min(0.995, max(0.005, median))
    return max(MAD_TO_SIGMA * mad, math.sqrt(p * (1 - p) / requests), 0.01)


def sigma_log(mad: float, requests: int) -> float:
    return max(MAD_TO_SIGMA * mad, 1 / math.sqrt(requests), 0.05)


def robust_z(value: float, median: float, sigma: float) -> float:
    return min(LIMIT, max(-LIMIT, (value - median) / sigma))
