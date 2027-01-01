"""LLM adapter for the Gemini API (free tier), over plain HTTPS with httpx.

No SDK: one endpoint is all we use, and this keeps the request visible and
the image small. Swapping to Claude or OpenAI means one new adapter with the
same generate() method; nothing else changes.
"""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from documind.domain.models import Usage
from documind.ports import LLMUnavailable

logger = logging.getLogger(__name__)

_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
# Someone is waiting on /ask: one retry, and only a short wait. Longer waits
# go back to the client as Retry-After instead.
ATTEMPTS = 2
MAX_WAIT_S = 5.0


def _retry_after(response: httpx.Response) -> int | None:
    """Google's requested wait: the Retry-After header, or the body's
    RetryInfo.retryDelay ("68896s"), which is where a daily-quota 429 puts it."""
    header = response.headers.get("retry-after")
    if header and header.isdigit():
        return int(header)
    try:
        details = response.json()["error"]["details"]
    except (ValueError, KeyError, TypeError):
        return None
    for detail in details:
        delay = str(detail.get("retryDelay", ""))
        if delay.endswith("s") and delay[:-1].replace(".", "", 1).isdigit():
            return round(float(delay[:-1]))
    return None


class GeminiLLM:
    def __init__(
        self,
        api_key: str,
        model: str,
        client: httpx.AsyncClient | None = None,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._model = model
        # The free tier can take tens of seconds: 30 s timed out in the evals.
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=5.0))
        # Key in a header, not the URL, so it never lands in access logs.
        self._headers = {"x-goog-api-key": api_key}
        self._sleep = sleep

    async def generate(self, system: str, prompt: str) -> tuple[str, Usage]:
        """Transient failures (timeout, 5xx, a 429 with a short wait) get one
        retry; anything else becomes LLMUnavailable for the caller."""
        for attempt in range(1, ATTEMPTS + 1):
            try:
                return await self._once(system, prompt)
            except LLMUnavailable as err:
                wait = (
                    float(err.retry_after)
                    if err.retry_after is not None
                    else 1.0 + random.uniform(0, 1)  # noqa: S311 (jitter, not crypto)
                )
                if attempt == ATTEMPTS or not err.transient or wait > MAX_WAIT_S:
                    raise
                logger.warning("Gemini: %s; retrying in %.0fs", err, wait)
                await self._sleep(wait)
        raise AssertionError("unreachable")  # pragma: no cover

    async def _once(self, system: str, prompt: str) -> tuple[str, Usage]:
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
            raise LLMUnavailable(
                f"Gemini unreachable: {type(err).__name__}", transient=True
            ) from err

        if response.status_code == 429:
            retry = _retry_after(response)
            raise LLMUnavailable(
                "Gemini free-tier quota reached", 60 if retry is None else retry, transient=True
            )
        if response.status_code >= 500:
            raise LLMUnavailable(f"Gemini error {response.status_code}", transient=True)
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
