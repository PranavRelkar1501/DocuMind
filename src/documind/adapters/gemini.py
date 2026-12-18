"""LLM adapter for the Gemini API (free tier), over plain HTTPS with httpx.

No SDK: one endpoint is all we use, and this keeps the request visible and
the image small. Swapping to Claude or OpenAI means one new adapter with the
same generate() method; nothing else changes.
"""

from typing import Any

import httpx

from documind.domain.models import Usage
from documind.ports import LLMUnavailable

_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class GeminiLLM:
    def __init__(self, api_key: str, model: str, client: httpx.AsyncClient | None = None) -> None:
        self._model = model
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0))
        # Key in a header, not the URL, so it never lands in access logs.
        self._headers = {"x-goog-api-key": api_key}

    async def generate(self, system: str, prompt: str) -> tuple[str, Usage]:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            # Low temperature: we want faithful summaries of the sources, not creativity.
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 2048},
        }
        try:
            response = await self._client.post(
                f"{_BASE}/{self._model}:generateContent", json=body, headers=self._headers
            )
        except httpx.HTTPError as err:
            raise LLMUnavailable(f"Gemini unreachable: {type(err).__name__}") from err

        if response.status_code == 429:
            retry = response.headers.get("retry-after")
            raise LLMUnavailable(
                "Gemini free-tier quota reached", int(retry) if retry and retry.isdigit() else 60
            )
        if response.status_code >= 500:
            raise LLMUnavailable(f"Gemini error {response.status_code}")
        response.raise_for_status()  # 4xx other than 429 is our bug: let it surface
        return self._parse(response.json())

    @staticmethod
    def _parse(data: dict[str, Any]) -> tuple[str, Usage]:
        candidates = data.get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        # Skip "thought" parts some models return; keep only the answer text.
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        if not text:
            reason = candidates[0].get("finishReason") if candidates else "no candidates"
            raise LLMUnavailable(f"Gemini returned no text ({reason})")
        meta = data.get("usageMetadata", {})
        return text, Usage(meta.get("promptTokenCount", 0), meta.get("candidatesTokenCount", 0))

    async def aclose(self) -> None:
        await self._client.aclose()
