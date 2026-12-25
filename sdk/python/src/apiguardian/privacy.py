"""Pseudonyms, address handling and the local comparison of identifiers.

Everything that could identify a person or a record passes through this module, and only its
results are ever put into an event.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import threading
from collections import OrderedDict

_SALT_LABEL = "api-guardian/pseudonym/v1"
_PLAIN_ID = re.compile(r"[A-Za-z0-9_.:@-]{1,64}", re.ASCII)
_INTEGER = re.compile(r"-?[0-9]{1,40}", re.ASCII)


def _utf8(value: str) -> bytes:
    try:
        return value.encode("utf-8")
    except UnicodeEncodeError:
        # Lone surrogates become U+FFFD, which is what the Node SDK sends to its hash as well.
        repaired = value.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
        return repaired.encode("utf-8")


def derive_salt(key: str) -> str:
    return hmac.new(_utf8(key), _SALT_LABEL.encode(), hashlib.sha256).hexdigest()


def pseudonym(salt: str, value: str) -> str:
    return hmac.new(_utf8(salt), _utf8(value), hashlib.sha256).hexdigest()[:16]


def client_identifier(salt: str, value: str, hashed: bool) -> str:
    if not hashed and _PLAIN_ID.fullmatch(value):
        return value
    return pseudonym(salt, value)


def normalize_ip(raw: str | None, truncate: bool) -> str | None:
    """Return a canonical address, or None when the text is not an address."""
    text = (raw or "").strip()
    if text.startswith("["):
        text = text[1:].partition("]")[0]
    elif text.count(":") == 1:
        text = text.partition(":")[0]
    try:
        address = ipaddress.ip_address(text.partition("%")[0])
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if truncate:
        prefix = 24 if address.version == 4 else 48
        address = ipaddress.ip_network((address, prefix), strict=False).network_address
    return str(address)


class SequenceTracker:
    """Remembers the last numeric identifier per actor and route, in memory only."""

    def __init__(self, capacity: int = 1000) -> None:
        self._capacity = capacity
        self._last: OrderedDict[tuple[str, str], int] = OrderedDict()
        self._lock = threading.Lock()

    def observe(self, actor: str | None, route: str, value: str | None) -> bool | None:
        if actor is None or value is None or not _INTEGER.fullmatch(value):
            return None
        number = int(value)
        with self._lock:
            previous = self._last.pop((actor, route), None)
            self._last[(actor, route)] = number
            if len(self._last) > self._capacity:
                self._last.popitem(last=False)
        return None if previous is None else 1 <= abs(number - previous) <= 10

    def __len__(self) -> int:
        return len(self._last)
