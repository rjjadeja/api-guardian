from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.ai.provider import MAX_OUTPUT_TOKENS, TEMPERATURE, ProviderResult, post_json, unusable

DEFAULT_MODEL = "llama3.2"


class OllamaProvider:
    name = "ollama"

    def __init__(self, base_url: str, model: str | None = None) -> None:
        self.model = model or DEFAULT_MODEL
        self._url = f"{base_url.rstrip('/')}/api/chat"

    async def generate_json(
        self, system: str, prompt: str, schema: Mapping[str, Any], timeout: float
    ) -> ProviderResult:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "stream": False,
            "format": schema,
            "options": {"temperature": TEMPERATURE, "num_predict": MAX_OUTPUT_TOKENS},
        }
        data = await post_json(self._url, body, {}, timeout)
        try:
            text = data["message"]["content"]
        except (KeyError, TypeError):
            raise unusable() from None
        if not isinstance(text, str):
            raise unusable()
        return ProviderResult(text, data.get("prompt_eval_count"), data.get("eval_count"))
