"""Command line of the simulator."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from .events import iter_events
from .live import LiveSender, RejectedError, http_post
from .profile import Profile
from .scenarios import SCENARIOS, Simulation, create_scenario


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="apiguardian_sim", description="Synthetic API traffic")
    commands = root.add_subparsers(dest="command", required=True)

    live = commands.add_parser("live", help="send traffic to a running platform in real time")
    live.add_argument("--url", default=os.environ.get("API_GUARDIAN_URL", "http://localhost:8083"))
    live.add_argument("--key", default=os.environ.get("API_GUARDIAN_KEY"), help="ingestion key")
    live.add_argument("--scenario", choices=list(SCENARIOS), default="normal")
    live.add_argument("--seed", type=int, default=1)
    live.add_argument("--minutes", type=float, help="stop after this time; without it the traffic goes on")

    events = commands.add_parser("events", help="print events of a scenario as JSON lines")
    events.add_argument("--scenario", choices=list(SCENARIOS), default="normal")
    events.add_argument("--seed", type=int, default=1)
    events.add_argument("--start", type=datetime.fromisoformat, default=datetime(2026, 1, 5, 12, tzinfo=UTC))
    events.add_argument("--minutes", type=float, default=5)

    commands.add_parser("scenarios", help="list the scenarios")
    return root


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    if arguments.command == "scenarios":
        for scenario in SCENARIOS.values():
            print(f"{scenario.name:24} {scenario.description}")
        return 0
    if arguments.command == "events":
        return print_events(arguments)
    return run_live(arguments)


def simulation(name: str, seed: int, start: datetime, *, live: bool) -> Simulation:
    profile = Profile(seed)
    return Simulation(profile, [create_scenario(name, profile, seed, start, live=live)])


def print_events(arguments: argparse.Namespace) -> int:
    start = arguments.start if arguments.start.tzinfo else arguments.start.replace(tzinfo=UTC)
    source = simulation(arguments.scenario, arguments.seed, start, live=False)
    for columns in source.slices(start, start + timedelta(minutes=arguments.minutes)):
        for event in iter_events(columns):
            print(json.dumps({**event, "ts": event["ts"].isoformat()}))
    return 0


def run_live(arguments: argparse.Namespace) -> int:
    if not arguments.key:
        print("An ingestion key is required: use --key or API_GUARDIAN_KEY.", file=sys.stderr)
        return 2
    start = datetime.now(UTC)
    until = start + timedelta(minutes=arguments.minutes) if arguments.minutes else None
    source = simulation(arguments.scenario, arguments.seed, start, live=True)
    sender = LiveSender(source, http_post(arguments.url, arguments.key))
    print(f"Sending {arguments.scenario} traffic to {arguments.url}", flush=True)
    try:
        stats = sender.run(until)
    except KeyboardInterrupt:
        stats = sender.stats
    except RejectedError as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    print(f"Sent {stats.sent} events, dropped {stats.dropped}")
    return 0
