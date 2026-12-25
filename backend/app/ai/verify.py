"""Checks of generated text against the evidence."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

from pydantic import ValidationError

from app.ai.client import InvalidOutputError
from app.ai.schemas import ReportContent, ReportEvidence
from app.detection.wording import is_neutral

_NUMBER = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?")
FREE_INTEGERS = 10


def numbers_in(text: str) -> list[float]:
    return [float(match.replace(",", "")) for match in _NUMBER.findall(text)]


def allowed_numbers(values: Iterable[float | None], texts: Iterable[str]) -> set[float]:
    """The given numbers, also as percentages, in every rounding to 0, 1 or 2 decimals."""
    exact = [abs(value) for value in values if value is not None]
    for text in texts:
        exact += numbers_in(text)
    exact += [value * 100 for value in exact]
    return {round(value, digits) for value in exact for digits in (0, 1, 2)} | set(exact)


def has_invented_number(text: str, allowed: set[float]) -> bool:
    return any(
        number not in allowed and not (number.is_integer() and number <= FREE_INTEGERS)
        for number in numbers_in(text)
    )


def evidence_numbers(evidence: Sequence[ReportEvidence]) -> set[float]:
    values: list[float | None] = []
    texts = []
    for item in evidence:
        values += [item.observed, item.expected_low, item.expected_high]
        texts += [item.text, item.subject]
    allowed = allowed_numbers(values, texts)
    for item in evidence:
        at = item.at
        allowed |= {float(part) for part in (at.year, at.month, at.day, at.hour, at.minute, at.second)}
    return allowed


def check_report(data: Any, evidence: Sequence[ReportEvidence]) -> ReportContent:
    try:
        content = ReportContent.model_validate(data)
    except ValidationError:
        raise InvalidOutputError("schema") from None
    if [cause.rank for cause in content.likely_causes] != list(range(1, len(content.likely_causes) + 1)):
        raise InvalidOutputError("ranks")
    known = {item.id for item in evidence}
    cited = [
        *(item.evidence_ids for item in [*content.what_happened, *content.evidence_shows]),
        *(cause.evidence_ids for cause in content.likely_causes),
    ]
    if any(not set(ids) <= known for ids in cited):
        raise InvalidOutputError("evidence_ids")
    allowed = evidence_numbers(evidence)
    for text in report_texts(content):
        if has_invented_number(text, allowed):
            raise InvalidOutputError("numbers")
        if not is_neutral(text):
            raise InvalidOutputError("wording")
    return content


def report_texts(content: ReportContent) -> list[str]:
    return [
        content.summary,
        *(statement.text for statement in [*content.what_happened, *content.evidence_shows]),
        *(text for cause in content.likely_causes for text in (cause.cause, cause.reasoning)),
        *content.next_checks,
    ]
