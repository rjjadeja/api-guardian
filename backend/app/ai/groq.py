from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.ai.provider import MAX_OUTPUT_TOKENS, TEMPERATURE, ProviderResult, post_json, unusable

BASE_URL = "https://api.groq.com"
DEFAULT_MODEL = "openai/gpt-oss-20b"


class GroqProvider:
    name = "groq"

    def __init__(self, api_key: str, model: str | None = None, base_url: str = BASE_URL) -> None:
        self.model = model or DEFAULT_MODEL
        self._key = api_key
        self._url = f"{base_url}/openai/v1/chat/completions"

    async def generate_json(
        self, system: str, prompt: str, schema: Mapping[str, Any], timeout: float
    ) -> ProviderResult:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "temperature": TEMPERATURE,
            "max_completion_tokens": MAX_OUTPUT_TOKENS,
            "response_format": {"type": "json_schema", "json_schema": {"name": "result", "schema": schema}},
        }
        data = await post_json(self._url, body, {"Authorization": f"Bearer {self._key}"}, timeout)
        try:
            text = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
            tokens = usage.get("prompt_tokens"), usage.get("completion_tokens")
        except (KeyError, IndexError, TypeError, AttributeError):
            raise unusable() from None
        if not isinstance(text, str):
            raise unusable()
        return ProviderResult(text, *tokens)
