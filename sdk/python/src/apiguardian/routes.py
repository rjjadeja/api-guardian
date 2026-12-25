"""Finds the route template of a request. The raw path never leaves this module."""

from __future__ import annotations

import re
from collections.abc import Iterable, MutableMapping
from typing import Any

Scope = MutableMapping[str, Any]

UNMATCHED = "__unmatched__"
_VALID = re.compile(r"/[^?#\s]{0,199}")
_CONVERTER = re.compile(r"\{([^{}:]+):[^{}]*\}")


def route_template(entry: Scope, scope: Scope, app: Any) -> str:
    """Return the template for a handled request.

    `entry` is a copy of the scope as it arrived and `scope` is the one the application changed.
    """
    route = scope.get("route")
    template: str | None
    if route is not None and scope.get("root_path", "") == entry.get("root_path", ""):
        template = _leaf(route, scope)
    else:
        # A mount can have parameters of its own and `root_path` holds their real values,
        # so the prefix has to be rebuilt from the mount templates.
        template = _search(getattr(app, "routes", None) or (), entry, scope)
    if template is None or not _VALID.fullmatch(template):
        return UNMATCHED
    return template


def _path(route: Any) -> str | None:
    path = getattr(route, "path", None)
    return _CONVERTER.sub(r"{\1}", path) if isinstance(path, str) else None


def _leaf(route: Any, scope: Scope) -> str | None:
    # FastAPI keeps the prefix of an included router apart from the route in recent versions. Older
    # ones copy the route with its full path and have no such context.
    context = (scope.get("fastapi") or {}).get("effective_route_context")
    if context is not None and getattr(context, "original_route", None) is route:
        return _path(context)
    return _path(route)


def _search(routes: Iterable[Any], scope: Scope, handled: Scope) -> str | None:
    partial: str | None = None
    for route in routes:
        match, child = route.matches(scope)
        if match.name == "NONE":
            continue
        if hasattr(route, "app") and not hasattr(route, "endpoint"):
            prefix = _path(route) or ""
            inner = getattr(route, "routes", None)
            if not inner:
                return f"{prefix}/{{path}}"
            rest = _search(inner, {**scope, **child}, handled)
            return None if rest is None else prefix + rest
        # An included router has no path of its own. It contains the route that was handled.
        template = _path(route) if hasattr(route, "path") else _leaf(handled.get("route"), handled)
        if match.name == "FULL":
            return template
        partial = partial or template
    return partial
