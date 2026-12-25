from __future__ import annotations

from collections.abc import Iterator

import pytest
from collector import Collector, running_collector

from apiguardian import client


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in ("KEY", "URL", "ENABLED", "HASH_SALT", "TRUNCATE_IP", "TRUST_PROXY"):
        monkeypatch.delenv(f"API_GUARDIAN_{name}", raising=False)
    yield
    for live in list(client._clients):
        live.shutdown(0)
        if live._thread is not None:
            # A sender that is still busy would write its warning into the next test.
            live._thread.join(5)
    client._clients.clear()


@pytest.fixture
def collector() -> Iterator[Collector]:
    with running_collector() as running:
        yield running
