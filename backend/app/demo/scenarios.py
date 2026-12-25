from __future__ import annotations

from datetime import datetime, timedelta
from functools import lru_cache

from apiguardian_sim.profile import Profile
from apiguardian_sim.routes import SHADOW_ROUTES
from apiguardian_sim.scenarios import Scenario, ShadowEndpoint, create_scenario

from app.demo.constants import SEED

SLICE = timedelta(seconds=10)


@lru_cache(maxsize=1)
def demo_profile() -> Profile:
    return Profile(SEED)


def slice_start(moment: datetime) -> datetime:
    """Traffic is generated in slices aligned to ten seconds."""
    return moment.replace(second=moment.second // 10 * 10, microsecond=0)


def scenario_of(name: str, seed: int, start: datetime, earlier_runs: int) -> Scenario:
    """The scenario of a run, always the same for the same arguments."""
    scenario = create_scenario(name, demo_profile(), seed, start, live=True)
    if isinstance(scenario, ShadowEndpoint):
        # A route is new only once, so each run takes the next one.
        scenario.use_route(earlier_runs % len(SHADOW_ROUTES))
    return scenario
