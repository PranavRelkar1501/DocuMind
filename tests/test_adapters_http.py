"""HTTP adapters against a mocked transport: the exact requests we send and
how every kind of response is handled, without touching the network."""

import json

import httpx
import pytest

from documind.adapters.cms_source import CmsSource
from documind.adapters.gemini import GeminiLLM
from documind.ports import LLMUnavailable


def _gemini(handler: httpx.MockTransport) -> GeminiLLM:
    return GeminiLLM("secret-key", "gemini-test", httpx.AsyncClient(transport=handler))


async def test_gemini_request_and_parsing() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "thinking...", "thought": True},
                                {"text": "Answer [1]."},
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 8},
            },
        )

    text, usage = await _gemini(httpx.MockTransport(handle)).generate("system", "prompt")
    assert text == "Answer [1]."
    assert (usage.input_tokens, usage.output_tokens) == (120, 8)
    request = seen[0]
    assert request.url.path.endswith("/models/gemini-test:generateContent")
    assert "secret-key" not in str(request.url)  # key travels in a header, not the URL
    assert request.headers["x-goog-api-key"] == "secret-key"
    body = json.loads(request.content)
    assert body["systemInstruction"]["parts"][0]["text"] == "system"


@pytest.mark.parametrize(
    ("response", "retry_after"),
    [
        (httpx.Response(429, headers={"retry-after": "30"}), 30),
        (httpx.Response(429), 60),
        (httpx.Response(503), None),
        (httpx.Response(200, json={"candidates": [{"finishReason": "SAFETY"}]}), None),
    ],
)
async def test_gemini_failures_become_llm_unavailable(
    response: httpx.Response, retry_after: int | None
) -> None:
    llm = _gemini(httpx.MockTransport(lambda _: response))
    with pytest.raises(LLMUnavailable) as caught:
        await llm.generate("s", "p")
    assert caught.value.retry_after == retry_after


async def test_gemini_network_error_is_unavailable() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=request)

    with pytest.raises(LLMUnavailable):
        await _gemini(httpx.MockTransport(fail)).generate("s", "p")


async def test_cms_source_follows_cursors_across_spaces() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        path, cursor = request.url.path, request.url.params.get("cursor")
        assert request.url.params.get("status", "published") == "published"
        if path == "/api/v1/spaces":
            return httpx.Response(200, json=[{"key": "a"}, {"key": "b"}])
        item = {"title": "T", "body": "B", "version": 1}
        if path == "/api/v1/spaces/a/content" and cursor is None:
            return httpx.Response(
                200, json={"items": [{**item, "slug": "one"}], "next_cursor": "c1"}
            )
        if path == "/api/v1/spaces/a/content" and cursor == "c1":
            return httpx.Response(
                200, json={"items": [{**item, "slug": "two"}], "next_cursor": None}
            )
        return httpx.Response(200, json={"items": [{**item, "slug": "three"}], "next_cursor": None})

    source = CmsSource("http://cms/", httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    docs = [d async for d in source.published()]
    assert [(d.space, d.slug) for d in docs] == [("a", "one"), ("a", "two"), ("b", "three")]
    assert docs[0].url == "http://cms/api/v1/spaces/a/content/one"
