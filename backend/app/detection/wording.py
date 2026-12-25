"""Wording rules for everything that is shown about a detection."""

from __future__ import annotations

import re

REVIEW = "flagged for review"
FORBIDDEN = re.compile(r"\b(attack\w*|breach\w*|malicious\w*|hack\w*)\b", re.IGNORECASE)


def title(text: str) -> str:
    return f"{text} {REVIEW}"


def is_neutral(text: str) -> bool:
    return FORBIDDEN.search(text) is None
