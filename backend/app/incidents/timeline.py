"""Order of events inside an incident. Pure functions."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core.clock import MINUTE
from app.detection.episodes import Detection
from app.detection.store import EndpointMinute
from app.detection.types import Baseline, DetectionType
from app.detection.zscore import robust_z, sigma_count
from app.incidents.model import EntryKind, TimelineEntry

DEGRADING = frozenset({DetectionType.ERROR_SPIKE, DetectionType.LATENCY_DRIFT})
ONSET_LOOKBACK = timedelta(minutes=20)
ONSET_MIN_REQUESTS = 5
CHANGE_LOOKBACK = timedelta(minutes=15)
CHANGE_MIN_Z = 3.0
CHANGE_MIN_RATIO = 1.5
CHANGE_MAX_RATIO = 0.67
WINDOW = timedelta(minutes=5)
_KIND_ORDER = {kind: number for number, kind in enumerate(EntryKind)}

type Label = Callable[[int], str]


def minute_value(minute: EndpointMinute, metric: str) -> float:
    """Value of one minute on the scale of the baseline; latency is a logarithm."""
    if metric == "ratio_5xx_5m":
        return minute.count_5xx / minute.request_count
    if metric == "ratio_4xx_5m":
        return minute.count_4xx / minute.request_count
    return math.log(max(1.0, minute.p95_ms if metric == "p95_5m" else minute.p99_ms))


def find_onset(
    minutes: Sequence[EndpointMinute], metric: str, baseline_median: float, observed: float
) -> datetime | None:
    """Walk back from the newest minute while it is at least half way to the observed value.

    Minutes with few requests are skipped and a single minute below the level is tolerated.
    """
    level = baseline_median + 0.5 * (observed - baseline_median)
    onset = None
    misses = 0
    for minute in sorted(minutes, key=lambda m: m.minute, reverse=True):
        if minute.request_count < ONSET_MIN_REQUESTS:
            continue
        if minute_value(minute, metric) >= level:
            onset = minute.minute
            misses = 0
        else:
            misses += 1
            if misses > 1:
                break
    return onset


@dataclass(frozen=True)
class TrafficChange:
    at: datetime
    observed: int
    median: float


def preceding_traffic_change(
    per_minute: Mapping[datetime, int], baseline: Baseline | None, onset: datetime
) -> TrafficChange | None:
    """The clearest change of the request volume in the quarter of an hour before a degradation."""
    if baseline is None:
        return None
    sigma = sigma_count(baseline.median, baseline.mad)
    best: tuple[float, TrafficChange] | None = None
    end = onset - CHANGE_LOOKBACK
    while end <= onset:
        requests = sum(per_minute.get(end - i * MINUTE, 0) for i in range(1, 6))
        z = abs(robust_z(requests, baseline.median, sigma))
        ratio = requests / max(baseline.median, 1.0)
        notable = z >= CHANGE_MIN_Z and (ratio >= CHANGE_MIN_RATIO or ratio <= CHANGE_MAX_RATIO)
        if notable and (best is None or z > best[0]):
            best = (z, TrafficChange(end, requests, baseline.median))
        end += MINUTE
    return best[1] if best else None


def first_degrading(detections: Sequence[Detection]) -> Detection | None:
    degrading = [d for d in detections if d.type in DEGRADING and d.endpoint_id is not None]
    if not degrading:
        return None
    return min(
        degrading,
        key=lambda d: (
            d.onset_at,
            d.type is not DetectionType.LATENCY_DRIFT,
            -(d.score or 0.0),
            d.endpoint_id or 0,
        ),
    )


def traffic_entry(change: TrafficChange | None, onset: datetime) -> TimelineEntry:
    if change is None:
        return TimelineEntry(
            "traffic",
            onset,
            EntryKind.TRAFFIC_CHANGE,
            "No notable change of traffic before",
            "The request volume of the service was at its usual level in the 15 minutes before.",
        )
    direction = "rose" if change.observed > change.median else "fell"
    return TimelineEntry(
        "traffic",
        change.at,
        EntryKind.TRAFFIC_CHANGE,
        f"Traffic {direction} before the degradation",
        f"{change.observed} requests in 5 minutes, usually about {round(change.median)}.",
    )


def format_value(value: float | None, unit: str) -> str:
    if value is None:
        return "unknown"
    if unit == "ratio":
        return f"{value * 100:.1f} percent"
    if unit == "ms":
        return f"{value:.0f} ms"
    return f"{value:.2f}" if unit in {"score", "days"} else f"{value:.0f}"


def describe(detection: Detection) -> str:
    observed = format_value(detection.observed_value, detection.unit)
    text = f"Observed {observed} in {detection.window_minutes} minutes"
    if detection.expected_high is not None:
        text += f", expected at most {format_value(detection.expected_high, detection.unit)}"
        if detection.type is DetectionType.TRAFFIC_DROP and detection.expected_low is not None:
            text = (
                f"Observed {observed} in {detection.window_minutes} minutes, "
                f"expected at least {format_value(detection.expected_low, detection.unit)}"
            )
    return text + ". Flagged for review."


def build_timeline(
    detections: Sequence[Detection],
    traffic: TimelineEntry | None,
    closed_at: datetime | None,
    label: Label,
) -> list[TimelineEntry]:
    first = first_degrading(detections)
    entries = [traffic] if traffic and first else []
    shown_endpoints = {first.endpoint_id} if first else set()
    for detection in sorted(detections, key=lambda d: (d.onset_at, d.first_window_end, d.dedup_key)):
        kind, title, detail = EntryKind.DETECTION, detection.title, describe(detection)
        if first is not None and detection.id == first.id and first.endpoint_id is not None:
            kind = EntryKind.FIRST_DEGRADATION
            title = f"{label(first.endpoint_id)} was the first endpoint to degrade"
            detail = f"{detection.title}. {detail}"
        elif (
            first is not None
            and detection.type in DEGRADING
            and detection.endpoint_id is not None
            and detection.endpoint_id not in shown_endpoints
        ):
            shown_endpoints.add(detection.endpoint_id)
            kind = EntryKind.DEGRADATION
            delay = max(0, (detection.onset_at - first.onset_at) // MINUTE)
            title = f"{label(detection.endpoint_id)} followed after {delay} min"
            detail = f"{detection.title}. {detail}"
        entries.append(
            TimelineEntry(
                f"{detection.id}",
                detection.onset_at,
                kind,
                title,
                detail,
                detection.id,
                detection.endpoint_id,
                detection.severity,
            )
        )
        if detection.ended_at is not None:
            entries.append(
                TimelineEntry(
                    f"{detection.id}-end",
                    detection.ended_at,
                    EntryKind.RECOVERY,
                    "Back to the expected range",
                    f"No longer observed: {detection.title}.",
                    detection.id,
                    detection.endpoint_id,
                )
            )
    if closed_at is not None:
        detail = "No further activity for 15 minutes, or all detections were handled."
        entries.append(TimelineEntry("closed", closed_at, EntryKind.CLOSED, "Incident closed", detail))
    return sorted(entries, key=lambda e: (e.at, _KIND_ORDER[e.kind]))


def incident_title(detections: Sequence[Detection]) -> str:
    primary = first_degrading(detections) or min(
        detections, key=lambda d: (-d.severity.rank, d.onset_at, d.dedup_key)
    )
    others = len(detections) - 1
    return f"{primary.title} and {others} more" if others else primary.title
