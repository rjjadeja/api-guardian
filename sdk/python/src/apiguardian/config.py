"""Options, their environment variables and their defaults."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from .privacy import derive_salt

Hook = Callable[[Any], Any]

DEFAULT_URL = "http://localhost:8083"
MAX_BATCH_SIZE = 500
_FALSE = {"false", "0", "off", "no"}
_TRUE = {"true", "1", "on", "yes"}


@dataclass(frozen=True)
class Config:
    key: str
    url: str
    hash_salt: str
    hash_client_id: bool
    truncate_ip: bool
    trust_proxy: bool
    credential_cookies: frozenset[str]
    exclude_routes: frozenset[str]
    queue_size: int
    batch_size: int
    flush_interval: float
    timeout: float
    client_id: Hook | None
    owner_id: Hook | None
    authenticated: Hook | None


class CaptureDisabled(Exception):
    """Capture stays off. The message is a warning for the log, or empty when it was asked for."""


def _flag(raw: str | None) -> bool | None:
    value = (raw or "").strip().lower()
    if value in _FALSE:
        return False
    return True if value in _TRUE else None


def _option(value: bool | None, raw: str | None) -> bool:
    return value if value is not None else bool(_flag(raw))


def load_config(
    *,
    key: str | None = None,
    url: str | None = None,
    enabled: bool = True,
    hash_salt: str | None = None,
    hash_client_id: bool = True,
    truncate_ip: bool | None = None,
    trust_proxy: bool | None = None,
    client_id: Hook | None = None,
    owner_id: Hook | None = None,
    authenticated: Hook | None = None,
    credential_cookies: Iterable[str] = (),
    exclude_routes: Iterable[str] = (),
    queue_size: int = 10_000,
    batch_size: int = 200,
    flush_interval: float = 5.0,
    timeout: float = 3.0,
    env: Mapping[str, str] | None = None,
) -> Config:
    env = os.environ if env is None else env
    # The variable wins over code, so an operator can switch capture off without a release.
    switch = _flag(env.get("API_GUARDIAN_ENABLED"))
    if not (enabled if switch is None else switch):
        raise CaptureDisabled("")

    key = (key or env.get("API_GUARDIAN_KEY") or "").strip()
    if not key:
        raise CaptureDisabled("API_GUARDIAN_KEY is not set, no request metadata is captured")
    if not key.isascii() or not key.isprintable():
        raise CaptureDisabled("the ingestion key is not valid, no request metadata is captured")

    url = (url or env.get("API_GUARDIAN_URL") or DEFAULT_URL).strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise CaptureDisabled("the API Guardian URL is not valid, no request metadata is captured")

    queue_size = max(1, int(queue_size))
    return Config(
        key=key,
        url=url,
        hash_salt=hash_salt or env.get("API_GUARDIAN_HASH_SALT") or derive_salt(key),
        hash_client_id=hash_client_id,
        truncate_ip=_option(truncate_ip, env.get("API_GUARDIAN_TRUNCATE_IP")),
        trust_proxy=_option(trust_proxy, env.get("API_GUARDIAN_TRUST_PROXY")),
        credential_cookies=frozenset(credential_cookies),
        exclude_routes=frozenset(exclude_routes),
        queue_size=queue_size,
        batch_size=min(max(1, int(batch_size)), MAX_BATCH_SIZE, queue_size),
        flush_interval=max(0.05, float(flush_interval)),
        timeout=max(0.05, float(timeout)),
        client_id=client_id,
        owner_id=owner_id,
        authenticated=authenticated,
    )
