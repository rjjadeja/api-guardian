"""Rules for the code itself."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
# Entry points that decide which clock the rest of the code gets.
WITH_REAL_TIME = {"core/clock.py", "evaluation/run.py"}
FORBIDDEN = {"now", "utcnow", "today", "time"}


def _calls(tree: ast.AST) -> Iterator[tuple[str, str]]:
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
        ):
            yield node.func.value.id, node.func.attr


def test_time_comes_from_the_clock() -> None:
    offenders = [
        f"{path.relative_to(APP).as_posix()}: {owner}.{name}()"
        for path in APP.rglob("*.py")
        if path.relative_to(APP).as_posix() not in WITH_REAL_TIME
        for owner, name in _calls(ast.parse(path.read_text(encoding="utf-8")))
        if owner in {"datetime", "date", "time"} and name in FORBIDDEN
    ]
    assert offenders == []


def test_statements_do_not_use_the_time_of_the_database() -> None:
    offenders = [
        path.name
        for path in APP.rglob("*.py")
        if any(word in path.read_text(encoding="utf-8").lower() for word in (" now()", "current_timestamp"))
    ]
    assert offenders == []
