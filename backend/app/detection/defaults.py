"""Every tuned number of the detectors. The evaluation report records the hash of this file."""

from __future__ import annotations

from dataclasses import dataclass

from app.detection.types import DetectionType as T
from app.detection.types import Scope


@dataclass(frozen=True)
class Threshold:
    default: float
    unit: str
    minimum: float
    maximum: float
    step: float = 1.25

    def effective(self, base: float, false_positives: int) -> float:
        return min(self.maximum, max(self.minimum, base * self.step**false_positives))


def _scaled(default: float, unit: str) -> Threshold:
    return Threshold(default, unit, 0.5 * default, 3 * default)


THRESHOLDS: dict[T, Threshold] = {
    T.TRAFFIC_SPIKE: _scaled(6.0, "z"),
    T.TRAFFIC_DROP: _scaled(5.0, "z"),
    T.ERROR_SPIKE: _scaled(6.0, "z"),
    T.LATENCY_DRIFT: _scaled(5.0, "z"),
    T.AUTH_FAILURE_BURST: _scaled(30, "count"),
    T.DESTRUCTIVE_BURST: _scaled(20, "count"),
    T.CROSS_TENANT_ACCESS: _scaled(10, "count"),
    T.ENUMERATION: _scaled(60, "count"),
    T.UNAUTHENTICATED_SUCCESS: _scaled(5, "count"),
    T.NEW_ENDPOINT: Threshold(3, "requests", 1, 50),
    T.QUIET_ENDPOINT: Threshold(7, "days", 1, 10),
    T.BEHAVIOURAL_OUTLIER: Threshold(1.15, "score", 1.0, 1.4, step=1.05),
}

SPIKE_MIN_REQUESTS = 100
SPIKE_MEDIUM_FACTOR = 5.0
# An hourly job fills one bucket in twelve. Median and spread do not show it, the 99th percentile does.
SPIKE_P99_FACTOR = 1.25

DROP_MIN_MEDIAN = 100
DROP_NEAR_TOTAL_MIN_MEDIAN = 50
DROP_COVERED_MINUTES = 10
DROP_SHARE = 0.5
DROP_NEAR_TOTAL_SHARE = 0.1
DROP_NEAR_TOTAL_Z = 0.6

ERROR_MIN_REQUESTS = 20
ERROR_MIN_ERRORS = 5
ERROR_MIN_INCREASE = {"5xx": 0.05, "4xx": 0.15}
ERROR_CRITICAL_SHARE = 0.5
ERROR_CRITICAL_REQUESTS = 100
ERROR_HIGH_SHARE = 0.2

LATENCY_MIN_REQUESTS = {"p95": 30, "p99": 200}
LATENCY_MIN_INCREASE = 0.5
LATENCY_MIN_INCREASE_MS = 50.0
LATENCY_HIGH_FACTOR = 5.0
LATENCY_MEDIUM_FACTOR = 2.5

AUTH_MIN_SHARE = 0.5
AUTH_OWN_FACTOR = 3.0
AUTH_HIGH_COUNT = 100
AUTH_SAME_BURST = 0.10

DESTRUCTIVE_MIN_Z = 6.0
DESTRUCTIVE_P99_FACTOR = 3.0
DESTRUCTIVE_WRITE_FACTOR = 5.0
DESTRUCTIVE_SENSITIVE_CALLS = 5

OWNERS_P99_FACTOR = 3.0
OWNERS_HIGH_SUCCESS = 0.5

ENUMERATION_P99_FACTOR = 3.0
ENUMERATION_SEQUENTIAL = 0.6
ENUMERATION_NOT_FOUND = 0.4
ENUMERATION_MIN_EVALUATED = 10
ENUMERATION_HIGH_RESOURCES = 300

NEW_ENDPOINT_MAX_AGE_HOURS = 24
QUIET_HISTORY_DAYS = 14

OUTLIER_MIN_REQUESTS = 10
OUTLIER_MEDIUM_SCORE = 1.25

MAX_ENDPOINTS_REPORTED = 3

# Scope, minimum number of samples and threshold factor, in the order in which they are tried.
FALLBACK = (
    (Scope.HOUR_OF_WEEK, 12, 1.0),
    (Scope.HOUR_OF_DAY, 36, 1.25),
    (Scope.ALL, 72, 1.5),
)
CLIENT_MIN_SAMPLES = 12
CLIENT_FACTOR = 1.5
PEERS_MIN_SAMPLES = 72
