"""Summary of evaluation results and the published document."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from app.detection.types import DetectionType
from app.evaluation.score import Counts, wilson

PATH = Path(__file__).resolve().parents[3] / "docs" / "evaluation.md"
GATE_MARGIN = 0.05
_RUNS = re.compile(r"<!-- runs -->\n(.*?)<!-- /runs -->", re.DOTALL)
_GATE = re.compile(r"<!-- gate -->\n```json\n(.*?)```\n<!-- /gate -->", re.DOTALL)


@dataclass
class Summary:
    detectors: dict[str, Counts] = field(default_factory=dict)
    scenarios: dict[str, Counts] = field(default_factory=dict)
    false_positives: dict[tuple[str, str, str], int] = field(default_factory=dict)
    runs: int = 0
    seeds: int = 0
    normal_days: float = 0.0
    normal_false_positives: int = 0
    normal_serious: int = 0
    first_endpoint: tuple[int, int] = (0, 0)
    severe_in_campaign: int = 0

    @property
    def total(self) -> Counts:
        result = Counts()
        for counts in self.detectors.values():
            result.add(counts)
        return result


def summarise(results: Iterable[Mapping[str, Any]]) -> Summary:
    summary = Summary(detectors={detector: Counts() for detector in DetectionType})
    seeds = set()
    for run in results:
        summary.runs += 1
        seeds.add(run["seed"])
        for detector, values in run["counts"].items():
            summary.detectors[detector].add(Counts(**values))
            summary.scenarios.setdefault(run["scenario"], Counts()).add(Counts(**values))
        for item in run["false_positives"]:
            key = (item["type"], run["scenario"], item["severity"])
            summary.false_positives[key] = summary.false_positives.get(key, 0) + 1
        if run["scenario"] == "normal":
            summary.normal_days += run["days"]
            summary.normal_false_positives += len(run["false_positives"])
            summary.normal_serious += sum(item["severity"] != "LOW" for item in run["false_positives"])
        if run["scenario"] == "marketing_spike":
            summary.severe_in_campaign += run["severe"]
        if "first_endpoint_correct" in run:
            correct, total = summary.first_endpoint
            summary.first_endpoint = correct + run["first_endpoint_correct"], total + 1
    summary.seeds = len(seeds)
    return summary


def _share(successes: int, total: int) -> str:
    interval = wilson(successes, total)
    if interval is None:
        return "n/a"
    return f"{100 * successes / total:.1f} % ({100 * interval[0]:.1f} to {100 * interval[1]:.1f})"


def _delay(delays: Sequence[float], q: float) -> str:
    return f"{np.percentile(delays, q) / 60:.1f} min" if delays else "n/a"


def _row(name: str, counts: Counts) -> str:
    return " | ".join(
        [
            f"| {name}",
            f"{counts.tp}",
            f"{counts.fp}",
            f"{counts.fn}",
            _share(counts.tp, counts.tp + counts.fp),
            _share(counts.tp, counts.tp + counts.fn),
            _delay(counts.delays, 50),
            f"{_delay(counts.delays, 90)} |",
        ]
    )


def tables(summary: Summary) -> str:
    correct, outages = summary.first_endpoint
    lines = [
        "| Detector | TP | FP | FN | Precision (95 % interval) | Recall (95 % interval) "
        "| Median time to detection | 90th percentile |",
        "|---|---|---|---|---|---|---|---|",
        *(_row(f"`{name}`", counts) for name, counts in summary.detectors.items()),
        _row("**All**", summary.total),
        "",
        "| Other figures | Result |",
        "|---|---|",
        f"| Runs | {summary.runs} runs over {summary.seeds} seeds |",
        f"| False positives per service day in `normal` | {_per_day(summary, serious=False)} |",
        f"| of these with severity `MEDIUM` or higher | {_per_day(summary, serious=True)} |",
        f"| `slow_dependency_outage` names the right first endpoint | {_share(correct, outages)} |",
        "| `HIGH` or `CRITICAL` detections in `marketing_spike` (must be 0) "
        f"| {summary.severe_in_campaign} |",
        "",
        "Results per scenario, over all detectors:",
        "",
        "| Scenario | TP | FP | FN |",
        "|---|---|---|---|",
        *(f"| `{name}` | {c.tp} | {c.fp} | {c.fn} |" for name, c in summary.scenarios.items()),
    ]
    if summary.false_positives:
        lines += [
            "",
            "Where the false positives come from:",
            "",
            "| Detector | Scenario | Severity | Count |",
        ]
        lines += ["|---|---|---|---|"]
        ordered = sorted(summary.false_positives.items(), key=lambda item: (-item[1], item[0]))
        lines += [f"| `{d}` | `{s}` | {severity} | {n} |" for (d, s, severity), n in ordered]
    return "\n".join(lines)


def _per_day(summary: Summary, *, serious: bool) -> str:
    count = summary.normal_serious if serious else summary.normal_false_positives
    if not summary.normal_days:
        return "n/a"
    return f"{count / summary.normal_days:.2f} ({count} in {summary.normal_days:.1f} days)"


def weak_points(summary: Summary) -> str:
    """Detectors below 90 percent, named explicitly."""
    lines = []
    for name, counts in summary.detectors.items():
        for measure, value in (("precision", counts.precision), ("recall", counts.recall)):
            if value is not None and value < 0.9:
                lines.append(f"- `{name}`: {measure} {100 * value:.1f} %")
    return "\n".join(lines) or "- No detector is below 90 percent in precision or recall."


TEMPLATE = """# Evaluation of the detectors

This file is written by `python -m app.evaluation.run --profile report`. Do not edit the figures by hand.

The production detectors, engine, incident correlation and outlier model run against rollups in memory with \
a clock that is moved minute by minute. For each seed the platform first learns from 14 days of synthetic \
history. Then each of the 13 scenarios runs with 30 minutes of normal traffic before and after it, at a \
random time of the week. The method is fixed in section 19 of \
[the low level design](architecture/lld.md#19-evaluation-method).

- Date: {date}
- Seeds: {seeds}. The thresholds were chosen with the seeds 1000 to 1019, which are not part of these figures.
- SHA-256 of `detection/defaults.py`: `{fingerprint}`
- Simulator version: {simulator}

## Results

One episode of a detection is one unit. Intervals are 95 percent Wilson intervals. Time to detection is \
measured from the start of the label to the evaluation, including 20 seconds of grace.

{tables}

## Weak points

{weak}

## Limits of these figures

- The traffic is synthetic, and the same team wrote the generator and the detectors. Results on real \
traffic will differ, and will probably be worse.
- Separate seeds protect against tuning to the published runs. They do not protect against a simulator that \
is easier than reality.
- Each run contains one scenario. Overlapping problems are not measured.
- The confidence intervals describe the variation between runs of this simulator, nothing else.

## Report runs

A change of a threshold, a detector or a scenario because of a report uses up its seeds. The next report \
then takes the next block of 30.

| Date | Seeds | Defaults | Simulator | Precision | Recall | Note |
|---|---|---|---|---|---|---|
<!-- runs -->
{runs}<!-- /runs -->

## Limits for continuous integration

The job `python -m app.evaluation.run --profile ci` uses the seeds 9000 to 9004 and fails when a detector \
falls below these values. They are five percentage points below the results of the commit that wrote them.

<!-- gate -->
```json
{gate}
```
<!-- /gate -->
"""


def write(path: Path, summary: Summary, entry: Mapping[str, str], fingerprint: str) -> None:
    """Write the document. Earlier report runs and the limits are kept."""
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    runs = found[1] if (found := _RUNS.search(old)) else ""
    gate = found[1].strip() if (found := _GATE.search(old)) else "{}"
    total = summary.total
    line = " | ".join(
        [
            f"| {entry['date']}",
            entry["seeds"],
            f"`{entry['defaults']}`",
            entry["simulator"],
            _share(total.tp, total.tp + total.fp),
            _share(total.tp, total.tp + total.fn),
            f"{entry['note'] or 'first report'} |",
        ]
    )
    text = TEMPLATE.format(
        date=entry["date"],
        seeds=entry["seeds"],
        simulator=entry["simulator"],
        fingerprint=fingerprint,
        tables=tables(summary),
        weak=weak_points(summary),
        runs=f"{runs}{line}\n",
        gate=gate,
    )
    path.write_text(text, encoding="utf-8", newline="\n")


def write_gate(path: Path, summary: Summary) -> None:
    limits: dict[str, dict[str, float]] = {}
    for name, counts in summary.detectors.items():
        values = {"precision": counts.precision, "recall": counts.recall}
        limits[name] = {
            measure: round(max(0.0, value - GATE_MARGIN), 3)
            for measure, value in values.items()
            if value is not None
        }
    block = f"<!-- gate -->\n```json\n{json.dumps(limits, indent=2)}\n```\n<!-- /gate -->"
    text = path.read_text(encoding="utf-8")
    path.write_text(_GATE.sub(lambda _: block, text), encoding="utf-8", newline="\n")


def check_gate(path: Path, summary: Summary) -> list[str]:
    """Return a message for each detector below its limits."""
    found = _GATE.search(path.read_text(encoding="utf-8"))
    limits = json.loads(found[1]) if found else {}
    if not limits:
        return [f"{path.name} has no limits; write them with --write-gate."]
    failures = []
    for name, wanted in limits.items():
        counts = summary.detectors[name]
        for measure, minimum in wanted.items():
            value = getattr(counts, measure)
            if value is None or value < minimum:
                shown = "n/a" if value is None else f"{value:.3f}"
                failures.append(f"{name}: {measure} {shown} is below {minimum:.3f}")
    return failures
