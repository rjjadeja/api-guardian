"""Comparison of detections with labels, and the statistics of the comparison."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta

from apiguardian_sim.scenarios import ANY, Label

from app.detection.episodes import Detection
from app.detection.types import SubjectKind

TOLERANCE = timedelta(minutes=10)
Z95 = 1.959964


@dataclass
class Counts:
    tp: int = 0
    fp: int = 0
    fn: int = 0
    delays: list[float] = field(default_factory=list)  # seconds from label start to evaluation

    def add(self, other: Counts) -> None:
        self.tp += other.tp
        self.fp += other.fp
        self.fn += other.fn
        self.delays += other.delays

    @property
    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else None

    @property
    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else None


def _subject(detection: Detection, label: Callable[[int], str]) -> str:
    if detection.subject_kind is SubjectKind.ENDPOINT:
        return label(detection.endpoint_id or 0)
    return detection.subject_key


def matches(expected: Label, detection: Detection, subject: str) -> bool:
    return (
        expected.type == detection.type
        and expected.variant == detection.variant
        and expected.subject_kind == detection.subject_kind
        and expected.subject in {ANY, subject}
        and expected.start <= detection.first_window_end <= expected.end + TOLERANCE
    )


def score(
    detections: Iterable[Detection],
    expected: Sequence[Label],
    acceptable: Sequence[Label],
    label: Callable[[int], str],
) -> tuple[dict[str, Counts], list[Detection]]:
    """Counts per detector, and the false positives. The unit is one episode."""
    result: dict[str, Counts] = {}
    found: set[int] = set()
    false_positives = []
    for detection in sorted(detections, key=lambda d: (d.first_window_end, d.dedup_key)):
        subject = _subject(detection, label)
        matching = [n for n, item in enumerate(expected) if matches(item, detection, subject)]
        fresh = [n for n in matching if n not in found]
        if fresh:
            found.add(fresh[0])
            counts = result.setdefault(detection.type, Counts())
            counts.tp += 1
            counts.delays.append((detection.detected_at - expected[fresh[0]].start).total_seconds())
        elif not matching and not any(matches(item, detection, subject) for item in acceptable):
            result.setdefault(detection.type, Counts()).fp += 1
            false_positives.append(detection)
    for number, item in enumerate(expected):
        if number not in found:
            result.setdefault(item.type, Counts()).fn += 1
    return result, false_positives


def wilson(successes: int, total: int) -> tuple[float, float] | None:
    """95 percent confidence interval of a proportion."""
    if total == 0:
        return None
    share = successes / total
    denominator = 1 + Z95**2 / total
    centre = (share + Z95**2 / (2 * total)) / denominator
    half = Z95 * math.sqrt(share * (1 - share) / total + Z95**2 / (4 * total**2)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)
