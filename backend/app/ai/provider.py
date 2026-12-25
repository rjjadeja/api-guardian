"""Interface of the language model providers and the choice between them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx

from app.core.settings import Settings

TEMPERATURE = 0.2
MAX_OUTPUT_TOKENS = 1_200

type FailureReason = Literal["NOT_CONFIGURED", "TIMEOUT", "PROVIDER_ERROR", "INVALID_OUTPUT", "RATE_LIMITED"]


@dataclass(frozen=True)
class ProviderResult:
    text: str
    input_tokens: int | None
    output_tokens: int | None


class ProviderError(Exception):
    def __init__(self, reason: FailureReason, code: str, *, retryable: bool) -> None:
        super().__init__(code)
        self.reason: FailureReason = reason
        self.code = code
        self.retryable = retryable


class Provider(Protocol):
    name: str
    model: str

    async def generate_json(
        self, system: str, prompt: str, schema: Mapping[str, Any], timeout: float
    ) -> ProviderResult:
        """Return the text of the answer, which should be JSON. Raises ProviderError."""


async def post_json(
    url: str, body: Mapping[str, Any], headers: Mapping[str, str], timeout: float
) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, json=body, headers=dict(headers))
    except httpx.TimeoutException:
        raise ProviderError("TIMEOUT", "timeout", retryable=True) from None
    except httpx.HTTPError as error:
        raise ProviderError("PROVIDER_ERROR", type(error).__name__, retryable=True) from None
    if response.status_code >= 400:
        code = f"http_{response.status_code}"
        raise ProviderError("PROVIDER_ERROR", code, retryable=response.status_code >= 500)
    try:
        data = response.json()
    except ValueError:
        raise unusable() from None
    if not isinstance(data, dict):
        raise unusable()
    return data


def unusable() -> ProviderError:
    return ProviderError("INVALID_OUTPUT", "unexpected_response", retryable=True)


def create_provider(settings: Settings) -> Provider | None:
    """Return the configured provider, or None when its key or address is missing."""
    from app.ai.gemini import GeminiProvider  # noqa: PLC0415 - the providers import this module
    from app.ai.groq import GroqProvider  # noqa: PLC0415
    from app.ai.ollama import OllamaProvider  # noqa: PLC0415

    if settings.llm_provider == "ollama":
        if settings.ollama_base_url is None:
            return None
        return OllamaProvider(settings.ollama_base_url, settings.llm_model)
    if settings.llm_api_key is None:
        return None
    key = settings.llm_api_key.get_secret_value()
    if settings.llm_provider == "groq":
        return GroqProvider(key, settings.llm_model)
    return GeminiProvider(key, settings.llm_model)
