"""Repeatable traffic, labels and the two ways to aggregate it."""

from __future__ import annotations

import gzip
import json
from collections import Counter
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from apiguardian_sim.cli import main
from apiguardian_sim.events import from_us, iter_events, to_us
from apiguardian_sim.live import LiveSender, RejectedError, http_post
from apiguardian_sim.profile import Profile
from apiguardian_sim.rollups import ClientRouteRow, ClientRow, aggregate, frame_rows, history, summarise
from apiguardian_sim.routes import ROUTES
from apiguardian_sim.scenarios import SCENARIOS, Simulation, create_scenario

START = datetime(2026, 1, 14, 12, 0, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
IDS = {number: number + 1 for number in range(len(ROUTES))}


def actor_order(row: ClientRow | ClientRouteRow) -> tuple[datetime, str, str, int]:
    endpoint_id = row.endpoint_id if isinstance(row, ClientRouteRow) else 0
    return row.minute, row.actor_kind, row.actor_key, endpoint_id


def simulate(name: str, seed: int = 5, minutes: int = 6, *, live: bool = False) -> Simulation:
    profile = Profile(seed)
    return Simulation(profile, [create_scenario(name, profile, seed, START, live=live)])


@pytest.mark.parametrize("name", list(SCENARIOS))
class TestScenarios:
    def test_repeatable_and_independent_of_the_slices(self, name: str) -> None:
        whole = simulate(name).events(START, START + 3 * MINUTE)
        parts = [
            simulate(name).events(START + n * timedelta(seconds=10), START + (n + 1) * timedelta(seconds=10))
            for n in range(18)
        ]
        assert np.concatenate([part.ts for part in parts]).tolist() == whole.ts.tolist()
        assert np.concatenate([part.status for part in parts]).tolist() == whole.status.tolist()

    def test_labels_describe_the_scenario(self, name: str) -> None:
        for live in (False, True):
            scenario = simulate(name, live=live).scenarios[0]
            assert {label.type for label in scenario.expected()} == set(scenario.expected_types)
            assert all(
                scenario.start <= label.start < label.end <= scenario.end for label in scenario.expected()
            )
            assert scenario.end - scenario.start == timedelta(
                minutes=scenario.live_minutes if live else scenario.minutes
            )

    def test_both_aggregations_agree(self, name: str) -> None:
        columns = simulate(name).events(START, START + 4 * MINUTE)
        fast = frame_rows(summarise(columns), IDS)
        sensitive = [IDS[n] for n, route in enumerate(ROUTES) if route.sensitive]
        ids = {(route.method, route.path): IDS[n] for n, route in enumerate(ROUTES)}
        slow = aggregate(iter_events(columns), ids, sensitive)
        assert len(fast.metrics) == len(slow.metrics)
        for a, b in zip(fast.metrics, slow.metrics, strict=True):
            for column in ("minute", "endpoint_id", "request_count", "count_404", "count_5xx"):
                assert getattr(a, column) == getattr(b, column)
            # Events carry latencies with three decimals, the columns do not.
            assert a.latency_p95_ms == pytest.approx(b.latency_p95_ms, abs=0.001)
            assert a.latency_sum_ms == pytest.approx(b.latency_sum_ms, abs=0.001 * a.request_count)
        for rows in ("clients", "client_routes"):
            first, second = (sorted(getattr(side, rows), key=actor_order) for side in (fast, slow))
            assert first == second


def test_other_seeds_give_other_traffic() -> None:
    first, second = (simulate("normal", seed).events(START, START + MINUTE) for seed in (1, 2))
    assert first.ts.tolist() != second.ts.tolist()


def test_times_are_in_range_and_ordered() -> None:
    columns = simulate("marketing_spike").events(START, START + 6 * MINUTE)
    assert (np.diff(columns.ts) >= 0).all()
    assert from_us(int(columns.ts[0])) >= START
    assert to_us(START + 6 * MINUTE) > columns.ts[-1]


def test_scenario_changes_only_its_own_time() -> None:
    normal = Simulation(Profile(5)).events(START - 5 * MINUTE, START)
    changed = simulate("traffic_loss").events(START - 5 * MINUTE, START)
    assert normal.ts.tolist() == changed.ts.tolist()


def test_history_follows_the_same_distributions_as_live_traffic() -> None:
    """Demo and evaluation learn from the block form and are judged with the minute form."""
    end = START + timedelta(hours=6)
    totals, slow = [], []
    for seed in range(1, 6):
        profile = Profile(seed)
        live = Simulation(profile).events(START, end)
        blocks = list(history(profile, START, end, 6))
        totals.append((len(live), sum(len(block) for block in blocks)))
        slow.append(
            (np.percentile(live.latency, 95), np.percentile(np.concatenate([b.latency for b in blocks]), 95))
        )
    assert np.mean([a for a, _ in totals]) == pytest.approx(np.mean([b for _, b in totals]), rel=0.03)
    assert np.mean([a for a, _ in slow]) == pytest.approx(np.mean([b for _, b in slow]), rel=0.05)


class Receiver:
    def __init__(self, *answers: tuple[int, float]) -> None:
        self.answers = list(answers)
        self.bodies: list[dict[str, object]] = []
        self.waited: list[float] = []
        self.now = START

    def post(self, body: bytes) -> tuple[int, float]:
        self.bodies.append(json.loads(gzip.decompress(body)))
        return self.answers.pop(0) if self.answers else (202, 0.0)

    def sleep(self, seconds: float) -> None:
        self.waited.append(seconds)
        self.now += timedelta(seconds=seconds)

    def sender(self, name: str = "normal") -> LiveSender:
        return LiveSender(simulate(name, live=True), self.post, now=lambda: self.now, sleep=self.sleep)


class TestLive:
    def test_every_event_is_sent_once(self) -> None:
        receiver = Receiver()
        stats = receiver.sender().run(START + MINUTE)
        columns = simulate("normal", live=True).events(START, START + MINUTE)
        assert stats.sent == len(columns)
        assert stats.dropped == 0
        assert len({body["batch_id"] for body in receiver.bodies}) == len(receiver.bodies)

    def test_repeats_the_same_batch_after_an_error(self) -> None:
        receiver = Receiver((0, 0.0), (503, 7.0))
        assert receiver.sender().run(START + timedelta(seconds=5)).dropped == 0
        assert len({body["batch_id"] for body in receiver.bodies[:3]}) == 1
        assert 7.0 in receiver.waited

    def test_gives_up_on_a_batch(self) -> None:
        receiver = Receiver(*[(503, 0.0)] * 8)
        assert receiver.sender().run(START + timedelta(seconds=5)).dropped > 0

    def test_a_refused_key_stops_the_sender(self) -> None:
        with pytest.raises(RejectedError, match="401"):
            Receiver((401, 0.0)).sender().run(START + MINUTE)

    def test_address(self) -> None:
        with pytest.raises(ValueError, match="http"):
            http_post("file:///etc", "key")
        assert http_post("http://127.0.0.1:9", "key", timeout=0.5)(b"") == (0, 0.0)


class TestCommandLine:
    def test_scenarios(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["scenarios"]) == 0
        assert len(capsys.readouterr().out.splitlines()) == len(SCENARIOS)

    def test_events(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["events", "--scenario", "credential_stuffing", "--minutes", "1"]) == 0
        events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert Counter(event["status"] for event in events)[401] > 50

    def test_live_needs_a_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("API_GUARDIAN_KEY", raising=False)
        assert main(["live"]) == 2
