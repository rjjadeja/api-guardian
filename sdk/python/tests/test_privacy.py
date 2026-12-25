from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from apiguardian.privacy import (
    SequenceTracker,
    client_identifier,
    derive_salt,
    normalize_ip,
    pseudonym,
)

VECTORS: dict[str, Any] = json.loads(
    (Path(__file__).parents[2] / "test-vectors" / "privacy.json").read_text("utf-8")
)


@pytest.mark.parametrize("case", VECTORS["derived_salt"])
def test_derived_salt(case: dict[str, str]) -> None:
    assert derive_salt(case["key"]) == case["salt"]


@pytest.mark.parametrize("case", VECTORS["pseudonym"])
def test_pseudonym(case: dict[str, str]) -> None:
    assert pseudonym(case["salt"], case["value"]) == case["hash"]


@pytest.mark.parametrize("case", VECTORS["client_identifier_without_hashing"])
def test_client_identifier_without_hashing(case: dict[str, str]) -> None:
    assert client_identifier(case["salt"], case["value"], False) == case["expected"]


@pytest.mark.parametrize("case", VECTORS["ip"])
def test_ip(case: dict[str, str]) -> None:
    assert normalize_ip(case["input"], False) == case["full"]
    assert normalize_ip(case["input"], True) == case["truncated"]


@pytest.mark.parametrize("steps", VECTORS["sequence"])
def test_sequence(steps: list[dict[str, Any]]) -> None:
    tracker = SequenceTracker()
    for step in steps:
        result = tracker.observe(step["actor"], step["route"], step["value"])
        assert result is step["expected"], step


def test_sequence_tracker_forgets_the_least_recently_used_entry() -> None:
    tracker = SequenceTracker(capacity=2)
    tracker.observe("a", "/x", "1")
    tracker.observe("b", "/x", "1")
    tracker.observe("a", "/x", "2")
    tracker.observe("c", "/x", "1")
    assert len(tracker) == 2
    assert tracker.observe("a", "/x", "3") is True
    assert tracker.observe("b", "/x", "2") is None
