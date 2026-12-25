"""Run labelled scenarios through the production engine: `python -m app.evaluation.run`."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import apiguardian_sim
import numpy as np
from apiguardian_sim.events import EventColumns
from apiguardian_sim.profile import Profile
from apiguardian_sim.rollups import frame_rows, summarise
from apiguardian_sim.routes import DORMANT_INDEX, ROUTES
from apiguardian_sim.scenarios import (
    SCENARIOS,
    DormantEndpoint,
    Scenario,
    Simulation,
    SlowDependencyOutage,
    create_scenario,
)

from app.core.clock import MINUTE, FrozenClock
from app.core.schemas import Severity
from app.demo.history import HISTORY_DAYS, HISTORY_ROUTES, History, baselines, generate
from app.detection import defaults
from app.detection.baseline import BaselineTable
from app.detection.baseline_jobs import slots_of
from app.detection.defaults import THRESHOLDS
from app.detection.engine import evaluate
from app.detection.outlier_model import ModelScorer, train
from app.detection.types import EndpointInfo, OutlierScorer, Scope, ServiceContext
from app.evaluation import document
from app.evaluation.memory_store import MemoryRollupStore, MemoryStateStore
from app.evaluation.score import score

PROFILES = {"tune": range(1000, 1020), "report": range(5000, 5030), "ci": range(9000, 9005)}
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
HISTORY_END = datetime(2026, 1, 5, tzinfo=UTC)
WEEK_MINUTES = 7 * 24 * 60
LEAD = timedelta(minutes=30)
WARM_UP = timedelta(minutes=16)
GRACE = timedelta(seconds=20)
ENDPOINT_IDS = {number: number + 1 for number in range(len(ROUTES))}
GENERAL = ((Scope.ALL, 0),)
HERE = Path(__file__).parent
RESULTS = Path("evaluation-results")


@dataclass(frozen=True)
class Service:
    """The learned state that all scenarios of a seed share."""

    profile: Profile
    history: History
    model: OutlierScorer | None
    traffic_days: frozenset[date]


def learn(seed: int) -> Service:
    profile = Profile(seed)
    history = generate(profile, HISTORY_END, ENDPOINT_IDS)
    model = train(history.training)
    first = HISTORY_END.date() - timedelta(days=HISTORY_DAYS)
    return Service(
        profile,
        history,
        ModelScorer(model) if model else None,
        # The days between the history and the scenario had traffic as well; they are not generated.
        frozenset(first + timedelta(days=number) for number in range(HISTORY_DAYS + 9)),
    )


def start_of(seed: int, number: int) -> datetime:
    minute = np.random.default_rng([seed, 9, number]).integers(0, WEEK_MINUTES)
    return HISTORY_END + LEAD + int(minute) * MINUTE


def _endpoints(service: Service, scenario: Scenario, columns: EventColumns) -> dict[int, EndpointInfo]:
    """Inventory at the end of the run. `known_at` hides what was not yet visible."""
    beginning = HISTORY_END - timedelta(days=HISTORY_DAYS)
    result = {
        number: EndpointInfo(
            id=ENDPOINT_IDS[number],
            method=ROUTES[number].method,
            route=ROUTES[number].path,
            first_seen_at=beginning,
            last_seen_at=HISTORY_END,
            is_sensitive=ROUTES[number].sensitive,
            auth_expectation=service.history.expectations[number],
        )
        for number in HISTORY_ROUTES
    }
    for number in sorted(set(columns.endpoint.tolist()) - set(result)):
        first = EPOCH + timedelta(microseconds=int(columns.ts[columns.endpoint == number].min()))
        info = EndpointInfo(ENDPOINT_IDS[number], ROUTES[number].method, ROUTES[number].path, first, first)
        if number == DORMANT_INDEX and isinstance(scenario, DormantEndpoint):
            silent = first - timedelta(days=scenario.silent_days)
            info = replace(info, first_seen_at=beginning, quiet_since=silent, resumed_at=first)
        result[number] = info
    return result


def known_at(endpoints: Mapping[int, EndpointInfo], moment: datetime) -> dict[int, EndpointInfo]:
    return {
        info.id: info
        for info in endpoints.values()
        if info.first_seen_at < moment and (info.resumed_at is None or info.resumed_at < moment)
    }


def _hours(start: datetime, end: datetime) -> Iterator[datetime]:
    moment = start.replace(minute=0)
    while moment < end:
        yield moment
        moment += timedelta(hours=1)


async def run_scenario(service: Service, name: str, seed: int, number: int) -> dict[str, Any]:
    begin = start_of(seed, number)
    scenario = create_scenario(name, service.profile, seed, begin)
    first, last = begin - LEAD, scenario.end + LEAD
    simulation = Simulation(service.profile, [scenario])
    columns = simulation.events(first - WARM_UP, last)
    rollups = frame_rows(summarise(columns), ENDPOINT_IDS)
    endpoints = _endpoints(service, scenario, columns)
    slots = [slot for hour in _hours(first, last) for slot in slots_of(hour)]
    tables = baselines(service.history, dict.fromkeys([*slots, *GENERAL]))
    store, state = MemoryRollupStore(rollups, service.traffic_days), MemoryStateStore()
    clock = FrozenClock(first + MINUTE + GRACE)
    thresholds = {detector: threshold.default for detector, threshold in THRESHOLDS.items()}
    by_hour: dict[datetime, BaselineTable] = {}
    window_end = first + MINUTE
    while window_end <= last:
        minute = window_end - MINUTE
        hour = minute.replace(minute=0)
        if hour not in by_hour:
            by_hour = {hour: BaselineTable(tables, minute)}
        context = ServiceContext(
            endpoints=known_at(endpoints, window_end),
            baselines=by_hour[hour],
            thresholds=thresholds,
            model=service.model,
            learning_completed_at=HISTORY_END - timedelta(days=HISTORY_DAYS - 1),
        )
        await evaluate(context, store, state, window_end, clock.now())
        clock.advance(MINUTE)
        window_end += MINUTE
    return _result(scenario, seed, state, endpoints, last - first)


def _result(
    scenario: Scenario,
    seed: int,
    state: MemoryStateStore,
    endpoints: Mapping[int, EndpointInfo],
    length: timedelta,
) -> dict[str, Any]:
    labels = {info.id: info.label for info in endpoints.values()}
    counts, false_positives = score(
        state.detections, scenario.expected(), scenario.acceptable(), lambda endpoint_id: labels[endpoint_id]
    )
    result: dict[str, Any] = {
        "seed": seed,
        "scenario": scenario.name,
        "start": scenario.start.isoformat(),
        "days": length / timedelta(days=1),
        "counts": {name: asdict(item) for name, item in sorted(counts.items())},
        "false_positives": [
            {
                "type": d.type,
                "variant": d.variant,
                "subject": labels[d.endpoint_id] if d.endpoint_id else d.subject_key,
                "severity": d.severity,
                "observed": d.observed_value,
                "score": d.score,
                "at": d.first_window_end.isoformat(),
            }
            for d in false_positives
        ],
        "severe": sum(d.severity in {Severity.HIGH, Severity.CRITICAL} for d in state.detections),
    }
    if isinstance(scenario, SlowDependencyOutage):
        named = {
            labels[i.first_degraded_endpoint_id]
            for i in state.incidents
            if i.first_degraded_endpoint_id is not None and i.last_activity_at >= scenario.start
        }
        result["first_endpoint_correct"] = named == {scenario.first_endpoint}
    return result


def run_seed(seed: int, names: Sequence[str]) -> list[dict[str, Any]]:
    service = learn(seed)
    numbers = {name: number for number, name in enumerate(SCENARIOS)}
    return [asyncio.run(run_scenario(service, name, seed, numbers[name])) for name in names]


def fingerprint() -> str:
    return hashlib.sha256(Path(defaults.__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def code_version(names: Sequence[str]) -> str:
    """Stored results are only valid for the code that produced them."""
    digest = hashlib.sha256(",".join(names).encode())
    for package in (Path(defaults.__file__).parent, Path(apiguardian_sim.__file__).parent, HERE):
        for file in sorted(package.rglob("*.py")):
            digest.update(file.read_bytes())
    return digest.hexdigest()[:12]


def run_profile(
    seeds: Sequence[int], names: Sequence[str], directory: Path, budget: float | None
) -> list[dict[str, Any]] | None:
    """Run the seeds that have no stored result. None means that the time was not enough for all."""
    directory.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    results = []
    for seed in seeds:
        file = directory / f"{seed}.json"
        if not file.exists():
            if budget is not None and time.monotonic() - started > budget:
                return None
            runs = run_seed(seed, names)
            file.write_text(json.dumps(runs, indent=1), encoding="utf-8")
            print(f"seed {seed} done after {time.monotonic() - started:.0f} s", flush=True)
        results += json.loads(file.read_text(encoding="utf-8"))
    return results


def parse_arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="app.evaluation.run", description=__doc__)
    parser.add_argument("--profile", choices=list(PROFILES), required=True)
    parser.add_argument("--first-seed", type=int, help="first seed of another block of the same size")
    parser.add_argument("--scenario", action="append", choices=list(SCENARIOS), help="default: all")
    parser.add_argument("--results", type=Path, default=RESULTS, help="directory for results per seed")
    parser.add_argument("--time-budget", type=float, help="seconds after which no new seed is started")
    parser.add_argument("--document", type=Path, default=document.PATH)
    parser.add_argument("--write-gate", action="store_true", help="store the limits for the ci profile")
    parser.add_argument("--note", default="", help="reason for a repeated report, shown in the document")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    logging.basicConfig(level=logging.WARNING)
    default = PROFILES[arguments.profile]
    first = arguments.first_seed if arguments.first_seed is not None else default.start
    seeds = range(first, first + len(default))
    names = arguments.scenario or list(SCENARIOS)
    directory = arguments.results / f"{arguments.profile}-{code_version(names)}"
    results = run_profile(seeds, names, directory, arguments.time_budget)
    if results is None:
        print("Not finished. Run the same command again to continue.")
        return 3
    summary = document.summarise(results)
    print(document.tables(summary))
    if arguments.profile == "report":
        entry = {
            "date": datetime.now(UTC).date().isoformat(),
            "seeds": f"{seeds.start} to {seeds.stop - 1}",
            "defaults": fingerprint()[:12],
            "simulator": apiguardian_sim.__version__,
            "note": arguments.note,
        }
        document.write(arguments.document, summary, entry, fingerprint())
    elif arguments.profile == "ci":
        if arguments.write_gate:
            document.write_gate(arguments.document, summary)
        failures = document.check_gate(arguments.document, summary)
        print("\n".join(failures) or "All detectors are within the limits.")
        return 1 if failures else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
