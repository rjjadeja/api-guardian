"""Every response in the tests is compared with the published contract."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

PATH = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.yaml"
METHODS = {"get", "post", "patch", "put", "delete"}


@lru_cache(maxsize=1)
def document() -> dict[str, Any]:
    content: dict[str, Any] = yaml.safe_load(PATH.read_text(encoding="utf-8"))
    return content


@lru_cache(maxsize=1)
def _registry() -> Registry[Any]:
    resource = Resource.from_contents(document(), default_specification=DRAFT202012)
    return Registry().with_resource("urn:contract", resource)


def _resolve(node: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Follow a reference and return the target with its address in the document."""
    reference = node["$ref"]
    target: Any = document()
    for part in reference.removeprefix("#/").split("/"):
        target = target[part.replace("~1", "/")]
    return target, reference


def validate(schema: dict[str, Any], value: Any) -> None:
    absolute = _absolute(schema)
    Draft202012Validator(absolute, registry=_registry(), format_checker=FormatChecker()).validate(value)


def _absolute(node: Any) -> Any:
    if isinstance(node, dict):
        return {
            key: f"urn:contract{value}" if key == "$ref" else _absolute(value) for key, value in node.items()
        }
    return [_absolute(item) for item in node] if isinstance(node, list) else node


def operations() -> dict[tuple[str, str], str]:
    return {
        (method, path): operation["operationId"]
        for path, item in document()["paths"].items()
        for method, operation in item.items()
        if method in METHODS
    }


def parameters(document_: dict[str, Any]) -> dict[str, set[tuple[str, str]]]:
    """Names and places of the parameters of each operation. Header names ignore case."""
    result = {}
    for item in document_["paths"].values():
        for method, operation in item.items():
            if method not in METHODS:
                continue
            found = set()
            for parameter in [*item.get("parameters", []), *operation.get("parameters", [])]:
                resolved = _resolve(parameter)[0] if "$ref" in parameter else parameter
                found.add((resolved["in"], resolved["name"].lower()))
            result[operation["operationId"]] = found
    return result


@lru_cache(maxsize=1)
def _patterns() -> list[tuple[re.Pattern[str], str]]:
    paths = sorted(document()["paths"], key=lambda path: path.count("{"))
    return [(re.compile(re.sub(r"\{\w+\}", "[^/]+", path)), path) for path in paths]


def schema_of(method: str, path: str, status: int) -> tuple[bool, dict[str, Any] | None]:
    """Whether the status is documented, and the schema of its body."""
    responses = document()["paths"][path][method]["responses"]
    response = responses.get(str(status)) or (responses.get("default") if status >= 500 else None)
    if response is None:
        return False, None
    if "$ref" in response:
        response, _ = _resolve(response)
    content = response.get("content", {})
    media = content.get("application/json") or content.get("application/problem+json")
    return True, media["schema"] if media else None


async def check_response(response: httpx.Response) -> None:
    path = response.request.url.path.removeprefix("/api/v1")
    method = response.request.method.lower()
    template = next((t for pattern, t in _patterns() if pattern.fullmatch(path)), None)
    if template is None or method not in document()["paths"][template]:
        return
    documented, schema = schema_of(method, template, response.status_code)
    assert documented, f"{method.upper()} {template} answered {response.status_code}, which is not documented"
    if schema is not None:
        await response.aread()
        validate(schema, response.json())


@lru_cache(maxsize=1)
def _evidence_table() -> dict[str, set[str]]:
    description = document()["components"]["schemas"]["EvidenceRow"]["description"]
    rows = [re.findall(r"`(\w+)`", line) for line in description.splitlines() if line.startswith("| `")]
    return {names[0]: set(names[1:]) for names in rows}


def evidence_columns(detector: str) -> set[str]:
    """Documented columns of the evidence rows of a detector."""
    return _evidence_table()[detector]
