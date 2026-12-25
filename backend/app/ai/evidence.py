"""Numbered evidence of an incident, with real names for people and aliases for the model."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.ai.schemas import ReportEvidence
from app.detection.episodes import Detection
from app.detection.types import DetectionType, SubjectKind
from app.incidents.model import EntryKind, TimelineEntry
from app.incidents.timeline import DEGRADING, Label, first_degrading, format_value

MAX_ITEMS = 40
_ALIAS = re.compile(r"\b(client|ip) ([A-Z]{1,2}|\d{1,2})\b", re.IGNORECASE)

_PHRASES = {
    DetectionType.TRAFFIC_SPIKE: "Requests to {subject}",
    DetectionType.TRAFFIC_DROP: "Requests to {subject}",
    DetectionType.ERROR_SPIKE: "Share of {variant} responses on {subject}",
    DetectionType.LATENCY_DRIFT: "Latency ({quantile}) of {subject}",
    DetectionType.AUTH_FAILURE_BURST: "Failed authentications from {subject}",
    DetectionType.DESTRUCTIVE_BURST: "{action} requests by {subject}",
    DetectionType.CROSS_TENANT_ACCESS: "Different record owners read by {subject}",
    DetectionType.ENUMERATION: "Different records of {endpoint} requested by {subject}",
    DetectionType.UNAUTHENTICATED_SUCCESS: "Successful responses without credentials on {subject}",
    DetectionType.NEW_ENDPOINT: "Requests to the new endpoint {subject}",
    DetectionType.QUIET_ENDPOINT: "Days without traffic before new requests to {subject}",
    DetectionType.BEHAVIOURAL_OUTLIER: "Score of the overall behaviour of {subject}",
}


@dataclass
class Names:
    """Names of subjects. With `use_aliases`, clients and addresses are replaced and can be restored."""

    label: Label
    use_aliases: bool = False
    _aliases: dict[tuple[SubjectKind, str], str] = field(default_factory=dict)

    def of(self, detection: Detection) -> str:
        kind, key = detection.subject_kind, detection.subject_key
        if kind is SubjectKind.SERVICE:
            return "the service"
        if kind is SubjectKind.ENDPOINT:
            return self.label(detection.endpoint_id or 0)
        if not self.use_aliases:
            return f"client {key}" if kind is SubjectKind.CLIENT else f"IP {key}"
        if (kind, key) not in self._aliases:
            number = sum(existing is kind for existing, _ in self._aliases)
            name = _letters(number) if kind is SubjectKind.CLIENT else str(number + 1)
            self._aliases[kind, key] = name
        return f"{'client' if kind is SubjectKind.CLIENT else 'IP'} {self._aliases[kind, key]}"

    def restore(self, text: str) -> str:
        known = {
            (("client" if kind is SubjectKind.CLIENT else "ip"), alias): key
            for (kind, key), alias in self._aliases.items()
        }

        def replace(match: re.Match[str]) -> str:
            key = known.get((match[1].lower(), match[2].upper()))
            return match[0] if key is None else f"{match[1]} {key}"

        return _ALIAS.sub(replace, text)


def _letters(number: int) -> str:
    first, second = divmod(number, 26)
    return (chr(64 + first) if first else "") + chr(65 + second)


def build_evidence(
    detections: Sequence[Detection], traffic: TimelineEntry | None, names: Names
) -> list[ReportEvidence]:
    ordered = sorted(detections, key=lambda d: (d.onset_at, d.first_window_end, d.dedup_key))
    first = first_degrading(ordered)
    items: list[ReportEvidence] = []

    def add(**values: object) -> None:
        items.append(ReportEvidence.model_validate({"id": f"E{len(items) + 1}", **values}))

    if traffic is not None and first is not None:
        text = f"{traffic.title}. {traffic.detail}"
        add(at=traffic.at, kind=EntryKind.TRAFFIC_CHANGE, subject="the service", text=text)
    degraded = {first.endpoint_id} if first else set()
    for detection in ordered:
        kind, remark = EntryKind.DETECTION, ""
        if first is not None and detection.id == first.id:
            kind, remark = EntryKind.FIRST_DEGRADATION, " This was the first endpoint to degrade."
        elif first and detection.type in DEGRADING and detection.endpoint_id not in degraded:
            degraded.add(detection.endpoint_id)
            delay = round((detection.onset_at - first.onset_at).total_seconds() / 60)
            kind, remark = EntryKind.DEGRADATION, f" It followed after {delay} minutes."
        add(
            at=detection.onset_at,
            kind=kind,
            subject=names.of(detection),
            metric=detection.metric,
            observed=detection.observed_value,
            expected_low=detection.expected_low,
            expected_high=detection.expected_high,
            unit=detection.unit,
            text=_sentence(detection, names) + remark,
        )
    for detection in ordered:
        if detection.ended_at is not None:
            text = f"{_phrase(detection, names)}: back to the expected range."
            add(at=detection.ended_at, kind=EntryKind.RECOVERY, subject=names.of(detection), text=text)
    return items[:MAX_ITEMS]


def _phrase(detection: Detection, names: Names) -> str:
    return _PHRASES[detection.type].format(
        subject=names.of(detection),
        endpoint=names.label(detection.endpoint_id) if detection.endpoint_id else "one route",
        variant=detection.variant,
        action="Delete" if detection.variant == "delete" else "Write",
        quantile="p99" if detection.metric.startswith("p99") else "p95",
    )


def _sentence(detection: Detection, names: Names) -> str:
    unit = detection.unit
    text = f"{_phrase(detection, names)}: {format_value(detection.observed_value, unit)}"
    if unit != "days":
        text += f" in {detection.window_minutes} minutes"
    if detection.type is DetectionType.TRAFFIC_DROP:
        return f"{text}, expected at least {format_value(detection.expected_low, unit)}."
    if detection.expected_high is None or detection.type in {
        DetectionType.NEW_ENDPOINT,
        DetectionType.QUIET_ENDPOINT,
    }:
        return f"{text}."
    return f"{text}, expected at most {format_value(detection.expected_high, unit)}."
