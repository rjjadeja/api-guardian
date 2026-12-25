"""Scoring, the published document and one real run through the engine."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from apiguardian_sim.scenarios import Label

from app.core.schemas import Severity
from app.detection.types import DetectionType, SubjectKind
from app.evaluation import document, run
from app.evaluation.score import score, wilson

from .builders import END, detection

D = DetectionType
MINUTE = timedelta(minutes=1)


def expected(subject: str = "GET /invoices", variant: str = "5xx", type_: str = "ERROR_SPIKE") -> Label:
    return Label(type_, variant, "ENDPOINT", subject, END - 5 * MINUTE, END + 5 * MINUTE)


def name(endpoint_id: int) -> str:
    return "GET /invoices"


class TestScore:
    def test_found(self) -> None:
        counts, wrong = score([detection()], [expected()], [], name)
        result = counts["ERROR_SPIKE"]
        assert (result.tp, result.fp, result.fn, wrong) == (1, 0, 0, [])
        assert result.delays == [320.0]

    def test_missed(self) -> None:
        counts, _ = score([], [expected()], [], name)
        assert counts["ERROR_SPIKE"].fn == 1

    @pytest.mark.parametrize(
        "change",
        [
            {"first_window_end": END + 16 * MINUTE},
            {"variant": "4xx"},
            {"subject_kind": SubjectKind.CLIENT, "subject_key": "x"},
            {"first_window_end": END - 6 * MINUTE},
        ],
    )
    def test_wrong(self, change: dict[str, Any]) -> None:
        counts, wrong = score([detection(**change)], [expected()], [], name)
        assert (counts["ERROR_SPIKE"].fp, counts["ERROR_SPIKE"].fn, len(wrong)) == (1, 1, 1)

    def test_second_episode_and_side_effects_are_not_counted(self) -> None:
        second = detection(first_window_end=END + MINUTE)
        slow = detection(D.LATENCY_DRIFT)
        counts, wrong = score(
            [detection(), second, slow], [expected()], [expected("*", "", "LATENCY_DRIFT")], name
        )
        assert wrong == []
        assert set(counts) == {"ERROR_SPIKE"}
        assert counts["ERROR_SPIKE"].tp == 1

    def test_wilson(self) -> None:
        assert wilson(0, 0) is None
        assert wilson(30, 30) == pytest.approx((0.8865, 1.0), abs=1e-4)
        assert wilson(50, 100) == pytest.approx((0.4038, 0.5962), abs=1e-4)


def results(found: int = 9, missed: int = 1) -> list[dict[str, Any]]:
    counts = {"tp": found, "fp": 1, "fn": missed, "delays": [60.0] * found}
    wrong = {"type": "ERROR_SPIKE", "severity": Severity.MEDIUM}
    values = {"seed": 1, "start": "", "days": 1.0, "severe": 0, "counts": {"ERROR_SPIKE": counts}}
    return [
        {**values, "scenario": "normal", "false_positives": [wrong]},
        {
            **values,
            "scenario": "slow_dependency_outage",
            "false_positives": [],
            "first_endpoint_correct": True,
        },
    ]


ENTRY = {"date": "2026-01-01", "seeds": "1 to 2", "defaults": "abc", "simulator": "1", "note": ""}


class TestDocument:
    def test_history_and_limits_are_kept(self, tmp_path: Path) -> None:
        path = tmp_path / "evaluation.md"
        summary = document.summarise(results())
        document.write(path, summary, ENTRY, "f" * 64)
        document.write_gate(path, summary)
        document.write(path, summary, {**ENTRY, "note": "second run"}, "f" * 64)
        text = path.read_text(encoding="utf-8")
        assert text.count("| 2026-01-01 |") == 2
        assert "second run" in text
        assert "`ERROR_SPIKE` | 18 | 2 | 2 | 90.0 %" in text
        assert "1.00 (1 in 1.0 days)" in text
        assert "| `ERROR_SPIKE` | `normal` | MEDIUM | 1 |" in text
        assert document.check_gate(path, summary) == []
        worse = document.summarise(results(5, 5))
        assert document.check_gate(path, worse) == [
            "ERROR_SPIKE: precision 0.833 is below 0.850",
            "ERROR_SPIKE: recall 0.500 is below 0.850",
        ]

    def test_weak_detectors_are_named(self) -> None:
        assert "`ERROR_SPIKE`: recall 50.0 %" in document.weak_points(document.summarise(results(5, 5)))

    def test_missing_limits_fail(self, tmp_path: Path) -> None:
        path = tmp_path / "evaluation.md"
        document.write(path, document.summarise(results()), ENTRY, "f")
        assert document.check_gate(path, document.summarise(results())) != []


def test_a_real_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two scenarios through learning, rollups, detectors, episodes and incidents."""
    monkeypatch.setitem(run.PROFILES, "tune", range(1000, 1001))
    arguments = ["--profile", "tune", "--results", str(tmp_path)]
    scenarios = ["--scenario", "bulk_deletion", "--scenario", "slow_dependency_outage"]
    assert run.main([*arguments, *scenarios, "--time-budget", "-1"]) == 3
    assert run.main([*arguments, *scenarios]) == 0
    stored = json.loads(next(tmp_path.glob("*/1000.json")).read_text(encoding="utf-8"))
    assert [entry["scenario"] for entry in stored] == ["bulk_deletion", "slow_dependency_outage"]
    assert stored[0]["counts"]["DESTRUCTIVE_BURST"]["tp"] == 1
    assert stored[1]["counts"]["ERROR_SPIKE"]["tp"] >= 1
    assert run.main([*arguments, *scenarios, "--time-budget", "-1"]) == 0, "stored results are used again"
    assert "DESTRUCTIVE_BURST" in capsys.readouterr().out
