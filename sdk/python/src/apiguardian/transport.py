"""Sends one batch over HTTP with a limit on the whole request, not only on each read."""

from __future__ import annotations

import http.client
import socket
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from time import time
from typing import Any


@dataclass(frozen=True)
class Reply:
    status: int
    retry_after: float | None = None


class _Deadline:
    """Closes the socket when the time is up, because socket timeouts restart with every read."""

    def __init__(self, seconds: float) -> None:
        self.expired = False
        self._connection: http.client.HTTPConnection | None = None
        self._timer = threading.Timer(seconds, self._expire)
        self._timer.daemon = True

    def __enter__(self) -> _Deadline:
        self._timer.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._timer.cancel()

    def watch(self, connection: http.client.HTTPConnection) -> None:
        self._connection = connection

    def _expire(self) -> None:
        self.expired = True
        sock = getattr(self._connection, "sock", None)
        if sock is not None:
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)


def _watched(
    factory: type[http.client.HTTPConnection], deadline: _Deadline
) -> Callable[..., http.client.HTTPConnection]:
    def create(*args: Any, **kwargs: Any) -> http.client.HTTPConnection:
        connection = factory(*args, **kwargs)
        deadline.watch(connection)
        return connection

    return create


class _Http(urllib.request.HTTPHandler):
    def __init__(self, deadline: _Deadline) -> None:
        super().__init__()
        self._deadline = deadline

    def http_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(_watched(http.client.HTTPConnection, self._deadline), req)


class _Https(urllib.request.HTTPSHandler):
    def __init__(self, deadline: _Deadline) -> None:
        super().__init__()
        self._deadline = deadline

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(_watched(http.client.HTTPSConnection, self._deadline), req)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the ingestion key to another address."""

    def redirect_request(self, *_: Any, **__: Any) -> None:
        return None


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(int(value)))
    except ValueError:
        pass
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - time())
    except (TypeError, ValueError):
        return None


def post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> Reply:
    """Send the body and return the answer. Raises OSError when there was none in time."""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with _Deadline(timeout) as deadline:
        opener = urllib.request.build_opener(_Http(deadline), _Https(deadline), _NoRedirect())
        try:
            with opener.open(request, timeout=timeout) as response:
                status = response.status
                retry_after = response.headers.get("Retry-After")
        except urllib.error.HTTPError as error:
            status = error.code
            retry_after = error.headers.get("Retry-After")
            error.close()
        except http.client.HTTPException as error:
            raise ConnectionError(type(error).__name__) from None
        if deadline.expired:
            raise TimeoutError
    return Reply(status, _retry_after(retry_after))
