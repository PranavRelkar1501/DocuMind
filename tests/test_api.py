"""The HTTP API, wired to fakes plus the real Postgres store."""

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from documind.adapters.pg_store import PostgresChunkStore
from documind.api import create_app
from documind.container import Container
from documind.ports import LLMUnavailable
from tests.conftest import CORPUS
from tests.fakes import FakeCache, FakeLimiter, FakeLLM, FakeSource, HashEmbedder

ADMIN = {"X-Admin-Key": "k" * 32}


@pytest.fixture
def container(store: PostgresChunkStore) -> Container:
    embedder = HashEmbedder()
    return Container(
        store=store,
        document_embedder=embedder,
        query_embedder=embedder,
        source=FakeSource(list(CORPUS)),
        llm=FakeLLM("Above 80 percent [1]."),
        admin_key="k" * 32,
        min_similarity=0.2,
    )


@pytest.fixture
async def client(container: Container) -> AsyncIterator[AsyncClient]:
    app = create_app(lambda: container)
    app.state.container = container  # ASGITransport doesn't run the lifespan
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def test_sync_needs_the_admin_key(client: AsyncClient) -> None:
    assert (await client.post("/api/v1/sync")).status_code == 401
    assert (await client.post("/api/v1/sync", headers={"X-Admin-Key": "wrong"})).status_code == 401
    response = await client.post("/api/v1/sync", headers=ADMIN)
    assert response.status_code == 200
    assert response.json()["added"] == 3


async def test_ask_returns_answer_with_citations(client: AsyncClient) -> None:
    await client.post("/api/v1/sync", headers=ADMIN)
    response = await client.post("/api/v1/ask", json={"question": "daemon scale out CPU"})
    assert response.status_code == 200
    body = response.json()
    assert body["answered"] is True
    assert body["citations"][0]["slug"] == "scaling-policy"
    assert body["input_tokens"] > 0


async def test_search_is_free_and_validated(client: AsyncClient, container: Container) -> None:
    await client.post("/api/v1/sync", headers=ADMIN)
    response = await client.get("/api/v1/search", params={"q": "memory leak auth"})
    assert response.json()["results"][0]["slug"] == "memory-leak-runbook"
    assert isinstance(container.llm, FakeLLM)
    assert container.llm.prompts == []
    assert (await client.get("/api/v1/search", params={"q": "x"})).status_code == 422
    bad_space = await client.get("/api/v1/search", params={"q": "ok ok", "space": "DROP TABLE"})
    assert bad_space.status_code == 422


async def test_quota_exhaustion_is_a_503_with_retry_after(
    client: AsyncClient, container: Container
) -> None:
    await client.post("/api/v1/sync", headers=ADMIN)
    assert isinstance(container.llm, FakeLLM)
    container.llm.error = LLMUnavailable("quota", retry_after=42)
    response = await client.post("/api/v1/ask", json={"question": "daemon scale out CPU"})
    assert response.status_code == 503
    assert response.headers["retry-after"] == "42"


async def test_ask_without_an_llm_configured(client: AsyncClient, container: Container) -> None:
    container.llm = None
    response = await client.post("/api/v1/ask", json={"question": "anything at all"})
    assert response.status_code == 503


async def test_ask_is_rate_limited_per_client(client: AsyncClient, container: Container) -> None:
    await client.post("/api/v1/sync", headers=ADMIN)
    container.rate_limiter = FakeLimiter(limit=2)
    container.cache = FakeCache()
    question = {"question": "daemon scale out CPU"}
    first = await client.post("/api/v1/ask", json=question)
    second = await client.post("/api/v1/ask", json=question)
    assert (first.json()["cached"], second.json()["cached"]) == (False, True)
    third = await client.post("/api/v1/ask", json=question)
    assert third.status_code == 429
    assert third.headers["retry-after"] == "30"
