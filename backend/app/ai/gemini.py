from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.ai.provider import MAX_OUTPUT_TOKENS, ProviderResult, post_json, unusable

BASE_URL = "https://generativelanguage.googleapis.com"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
API_REVISION = "2026-05-20"


class GeminiProvider:
    """Interactions API. Current models ignore a temperature, so none is sent."""

    name = "gemini"

    def __init__(self, api_key: str, model: str | None = None, base_url: str = BASE_URL) -> None:
        self.model = model or DEFAULT_MODEL
        self._key = api_key
        self._url = f"{base_url}/v1beta/interactions"

    async def generate_json(
        self, system: str, prompt: str, schema: Mapping[str, Any], timeout: float
    ) -> ProviderResult:
        body = {
            "model": self.model,
            "system_instruction": system,
            "input": prompt,
            "store": False,
            # Reasoning counts towards the output limit, so it is kept short.
            "generation_config": {"max_output_tokens": MAX_OUTPUT_TOKENS, "thinking_level": "minimal"},
            "response_format": {"type": "text", "mime_type": "application/json", "schema": schema},
        }
        headers = {"x-goog-api-key": self._key, "Api-Revision": API_REVISION}
        data = await post_json(self._url, body, headers, timeout)
        try:
            outputs = [step for step in data["steps"] if step["type"] == "model_output"]
            text = "".join(part["text"] for part in outputs[-1]["content"] if part["type"] == "text")
            usage = data.get("usage") or {}
            tokens = usage.get("total_input_tokens"), usage.get("total_output_tokens")
        except (KeyError, IndexError, TypeError, AttributeError):
            raise unusable() from None
        return ProviderResult(text, *tokens)
