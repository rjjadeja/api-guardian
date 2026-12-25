"""ASGI middleware that records metadata of each request after the response was sent."""

from __future__ import annotations

import inspect
import logging
import time
from collections.abc import Awaitable, Callable, Iterable, MutableMapping
from datetime import datetime, timezone
from typing import Any

from .client import Client
from .config import CaptureDisabled, Config, Hook, load_config
from .privacy import SequenceTracker, client_identifier, normalize_ip, pseudonym
from .routes import route_template

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
App = Callable[[Scope, Receive, Send], Awaitable[None]]

logger = logging.getLogger("apiguardian")

METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"})
MAX_LATENCY_MS = 600_000.0


class GuardianMiddleware:
    def __init__(
        self,
        app: App,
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
    ) -> None:
        self.app = app
        self._recorder: _Recorder | None = None
        try:
            config = load_config(
                key=key,
                url=url,
                enabled=enabled,
                hash_salt=hash_salt,
                hash_client_id=hash_client_id,
                truncate_ip=truncate_ip,
                trust_proxy=trust_proxy,
                client_id=client_id,
                owner_id=owner_id,
                authenticated=authenticated,
                credential_cookies=credential_cookies,
                exclude_routes=exclude_routes,
                queue_size=queue_size,
                batch_size=batch_size,
                flush_interval=flush_interval,
                timeout=timeout,
            )
            self._recorder = _Recorder(config)
        except CaptureDisabled as reason:
            if str(reason):
                logger.warning("API Guardian: %s", reason)
        except Exception as error:
            logger.warning("API Guardian: capture is off, invalid option: %s", type(error).__name__)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        recorder = self._recorder
        if recorder is None or scope["type"] != "http" or scope.get("method") not in METHODS:
            await self.app(scope, receive, send)
            return

        observation = _Observation(scope, self.app)

        async def observed_send(message: Message) -> None:
            await send(message)
            if observation.see(message):
                recorder.record(observation)

        try:
            await self.app(scope, receive, observed_send)
        except Exception:
            observation.status = 500
            recorder.record(observation)
            raise
        except BaseException:
            # Cancelled, usually because the client went away.
            if observation.status is not None:
                recorder.record(observation)
            raise
        if observation.status is None:
            observation.status = 500
        recorder.record(observation)

    def stats(self) -> dict[str, int]:
        if self._recorder is None:
            return {"captured": 0, "sent": 0, "dropped": 0, "queued": 0}
        return self._recorder.client.stats()


class _Observation:
    """What is known about one request while the application handles it."""

    __slots__ = (
        "app",
        "entry",
        "event_stream",
        "recorded",
        "scope",
        "size",
        "started",
        "status",
        "ts",
    )

    def __init__(self, scope: Scope, app: App) -> None:
        self.scope = scope
        # The application changes the scope while routing, so the original values are kept.
        self.entry = dict(scope)
        self.app = scope.get("app") or app
        self.ts = datetime.now(timezone.utc)
        self.started = time.perf_counter()
        self.status: int | None = None
        self.size = 0
        self.event_stream = False
        self.recorded = False

    def see(self, message: Message) -> bool:
        """Note one message of the response. Returns True after the last one."""
        try:
            kind = message["type"]
            if kind == "http.response.start":
                self.status = message["status"]
                for name, value in message.get("headers", ()):
                    if name.lower() == b"content-type":
                        self.event_stream = value.lower().startswith(b"text/event-stream")
            elif kind == "http.response.body":
                self.size += len(message.get("body", b""))
                return not message.get("more_body", False)
        except Exception:
            logger.debug("API Guardian: unexpected response message")
        return False


class _Recorder:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.client = Client(config)
        self._sequences = SequenceTracker()

    def record(self, seen: _Observation) -> None:
        if seen.recorded:
            return
        seen.recorded = True
        try:
            event = None if seen.event_stream else self._event(seen)
            if event is not None:
                self.client.submit(event)
        except Exception as error:
            logger.debug("API Guardian: a request was not captured: %s", type(error).__name__)

    def _event(self, seen: _Observation) -> dict[str, Any] | None:
        config = self.config
        latency = (time.perf_counter() - seen.started) * 1000
        route = route_template(seen.entry, seen.scope, seen.app)
        if route in config.exclude_routes:
            return None

        request = _request(seen.scope)
        client = _text(_call(config.client_id, request))
        client_id = client and client_identifier(config.hash_salt, client, config.hash_client_id)
        owner = _text(_call(config.owner_id, request))
        ip = self._ip(seen.entry)
        credentials = self._credentials_present(seen.entry)
        parameters = seen.scope.get("path_params") or {}
        resource = _text(next(reversed(parameters.values()), None))
        return {
            "ts": seen.ts.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "method": seen.entry["method"],
            "route": route,
            "status": seen.status,
            "latency_ms": round(min(latency, MAX_LATENCY_MS), 2),
            "response_bytes": 0 if seen.entry["method"] == "HEAD" else seen.size,
            "client_id": client_id,
            "ip": ip,
            "credentials_present": credentials,
            "authenticated": self._authenticated(request, credentials, seen.status),
            "owner_id": owner and pseudonym(config.hash_salt, owner),
            "resource_hash": resource and pseudonym(config.hash_salt, resource),
            "resource_sequential": self._sequences.observe(client_id or ip, route, resource),
        }

    def _authenticated(self, request: Any, credentials: bool, status: int | None) -> bool | None:
        if self.config.authenticated is not None:
            decision = _call(self.config.authenticated, request)
            return None if decision is None else bool(decision)
        return status != 401 if credentials else None

    def _credentials_present(self, scope: Scope) -> bool:
        cookies = self.config.credential_cookies
        for name, value in scope.get("headers", ()):
            lowered = name.lower()
            if lowered in (b"authorization", b"x-api-key"):
                return True
            if cookies and lowered == b"cookie":
                pairs = value.decode("latin-1").split(";")
                if any(pair.partition("=")[0].strip() in cookies for pair in pairs):
                    return True
        return False

    def _ip(self, scope: Scope) -> str | None:
        truncate = self.config.truncate_ip
        if self.config.trust_proxy:
            forwarded = [
                value.decode("latin-1")
                for name, value in scope.get("headers", ())
                if name.lower() == b"x-forwarded-for"
            ]
            address = normalize_ip(",".join(forwarded).rpartition(",")[2], truncate)
            if address is not None:
                return address
        peer = scope.get("client")
        return normalize_ip(peer[0], truncate) if peer else None


def _request(scope: Scope) -> Any:
    try:
        from starlette.requests import Request
    except ImportError:
        return scope
    return Request(scope)


def _call(hook: Hook | None, request: Any) -> Any:
    if hook is None:
        return None
    try:
        value = hook(request)
    except Exception as error:
        logger.debug("API Guardian: a hook failed: %s", type(error).__name__)
        return None
    if inspect.iscoroutine(value):
        value.close()
        logger.debug("API Guardian: hooks must be plain functions")
        return None
    return value


def _text(value: Any) -> str | None:
    if value is None:
        return None
    return str(value) or None
