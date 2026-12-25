"""Calls of the language model with cache, quota, one retry and a record of each attempt."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.ai import repository
from app.ai.provider import FailureReason, Provider, ProviderError, ProviderResult
from app.context import AppContext
from app.core.security import sha256

TIMEOUT_SECONDS = 12.0
ATTEMPTS = 2


class InvalidOutputError(ValueError):
    """The answer is not usable; the message is a short code without content of the answer."""


@dataclass(frozen=True)
class ModelRequest:
    purpose: str
    prompt_version: str
    system: str
    prompt: str
    schema: Mapping[str, Any]


@dataclass(frozen=True)
class Failure:
    reason: FailureReason


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def input_hash(request: ModelRequest, provider: Provider | None) -> bytes:
    names = [provider.name, provider.model] if provider else ["none", "none"]
    return sha256(canonical([request.purpose, request.prompt_version, *names, request.prompt]))


class ModelClient:
    def __init__(self, ctx: AppContext, provider: Provider | None) -> None:
        self._ctx = ctx
        self.provider = provider

    async def generate[T](
        self,
        request: ModelRequest,
        check: Callable[[Any], T],
        tenant_id: UUID | None,
        *,
        use_cache: bool = True,
    ) -> T | Failure:
        """Return the checked answer. `check` raises InvalidOutputError for an unusable one."""
        provider = self.provider
        if provider is None:
            return Failure("NOT_CONFIGURED")
        key = input_hash(request, provider)
        if use_cache:
            async with self._ctx.db.begin() as conn:
                cached = await repository.cached(conn, key)
            if cached is not None:
                return check(cached)
        failure = Failure("RATE_LIMITED")
        for attempt in range(1, ATTEMPTS + 1):
            limit = self._ctx.settings.ai_requests_per_minute
            if not (await self._ctx.counter.hit("ai", limit)).allowed:
                break
            started = time.perf_counter()
            result: ProviderResult | None = None
            try:
                result = await provider.generate_json(
                    request.system, request.prompt, request.schema, TIMEOUT_SECONDS
                )
                data = _parse(result.text)
                checked = check(data)
            except InvalidOutputError as error:
                await self._record(request, provider, tenant_id, attempt, started, result, str(error))
                failure = Failure("INVALID_OUTPUT")
                continue
            except ProviderError as error:
                await self._record(request, provider, tenant_id, attempt, started, result, error.code)
                failure = Failure(error.reason)
                if error.retryable:
                    continue
                break
            await self._record(request, provider, tenant_id, attempt, started, result, None)
            async with self._ctx.db.begin() as conn:
                await repository.put_cache(conn, key, request.purpose, data, self._ctx.clock.now())
            return checked
        return failure

    async def _record(
        self,
        request: ModelRequest,
        provider: Provider,
        tenant_id: UUID | None,
        attempt: int,
        started: float,
        result: ProviderResult | None,
        error_code: str | None,
    ) -> None:
        async with self._ctx.db.begin() as conn:
            await repository.record_request(
                conn,
                tenant_id=tenant_id,
                purpose=request.purpose,
                provider=provider.name,
                model=provider.model,
                attempt=attempt,
                latency_ms=round((time.perf_counter() - started) * 1000),
                success=error_code is None,
                error_code=error_code,
                input_tokens=result.input_tokens if result else None,
                output_tokens=result.output_tokens if result else None,
                created_at=self._ctx.clock.now(),
            )


def _parse(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        raise InvalidOutputError("not_json") from None
