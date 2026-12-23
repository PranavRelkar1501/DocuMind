"""Traces: each /ask step is a span in the right place, with the numbers that matter."""

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from documind.adapters.pg_store import PostgresChunkStore
from documind.container import Container
from documind.telemetry import current_trace_id, instrument_app, setup_tracing
from tests.conftest import CORPUS
from tests.fakes import FakeCache, FakeLLM, FakeSource, HashEmbedder

QUESTION = "When does the daemon scale out on CPU?"


@pytest.fixture(scope="session")
def _exporter() -> InMemorySpanExporter:
    # The global provider can be set once per process, so once per test session.
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    return exporter


@pytest.fixture
def spans(_exporter: InMemorySpanExporter) -> Iterator[InMemorySpanExporter]:
    _exporter.clear()
    yield _exporter
    _exporter.clear()


def _by_name(exporter: InMemorySpanExporter) -> dict[str, ReadableSpan]:
    return {s.name: s for s in exporter.get_finished_spans()}


def _parent(span: ReadableSpan, spans: dict[str, ReadableSpan]) -> str | None:
    if span.parent is None:
        return None
    return next(n for n, s in spans.items() if s.context.span_id == span.parent.span_id)


async def _container(store: PostgresChunkStore) -> Container:
    embedder = HashEmbedder()
    c = Container(
        store=store,
        document_embedder=embedder,
        query_embedder=embedder,
        source=FakeSource(list(CORPUS)),
        llm=FakeLLM("Above 80 percent [1]."),
        admin_key="k" * 32,
        min_similarity=0.2,
        cache=FakeCache(),
        model="model-a",
    )
    await c.sync()
    return c


async def test_ask_is_one_trace_with_every_step(
    store: PostgresChunkStore, spans: InMemorySpanExporter
) -> None:
    c = await _container(store)
    spans.clear()
    answerer = c.answerer()
    assert answerer is not None
    await answerer.ask(QUESTION)

    by_name = _by_name(spans)
    assert {n: _parent(s, by_name) for n, s in by_name.items()} == {
        "ask": None,
        "cache.lookup": "ask",
        "retrieve": "ask",
        "embed_query": "retrieve",
        "vector_search": "retrieve",
        "keyword_search": "retrieve",
        "chat model-a": "ask",
        "cache.store": "ask",
    }
    assert len({s.context.trace_id for s in by_name.values()}) == 1

    chat = by_name["chat model-a"].attributes or {}
    assert chat["gen_ai.request.model"] == "model-a"
    assert isinstance(chat["gen_ai.usage.input_tokens"], int)
    assert chat["gen_ai.usage.input_tokens"] > 0
    ask = by_name["ask"].attributes or {}
    assert (ask["documind.cached"], ask["documind.answered"]) == (False, True)
    hits = (by_name["retrieve"].attributes or {})["documind.hits"]
    assert isinstance(hits, int)
    assert hits >= 1


async def test_cache_hit_and_refusal_make_no_llm_span(
    store: PostgresChunkStore, spans: InMemorySpanExporter
) -> None:
    c = await _container(store)
    answerer = c.answerer()
    assert answerer is not None
    await answerer.ask(QUESTION)
    spans.clear()

    await answerer.ask(QUESTION)  # cached
    by_name = _by_name(spans)
    assert (by_name["cache.lookup"].attributes or {})["documind.cache_hit"] is True
    assert (by_name["ask"].attributes or {})["documind.cached"] is True
    assert not any(n.startswith("chat ") for n in by_name)
    assert "retrieve" not in by_name  # a hit skips retrieval too

    spans.clear()
    await answerer.ask("zebra migration patterns in antarctica")
    by_name = _by_name(spans)
    assert (by_name["retrieve"].attributes or {})["documind.hits"] == 0
    assert not any(n.startswith("chat ") for n in by_name)


async def test_sync_span_carries_the_report(
    store: PostgresChunkStore, spans: InMemorySpanExporter
) -> None:
    await _container(store)
    attributes = _by_name(spans)["sync"].attributes or {}
    assert (attributes["documind.sync.added"], attributes["documind.sync.chunks"]) == (3, 5)


def test_no_endpoint_means_no_export(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    assert setup_tracing(FastAPI()) is False
    assert current_trace_id() == "-"  # outside any span


async def test_http_spans_never_record_the_query_string() -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    app = FastAPI()

    @app.get("/api/v1/search")
    async def search(q: str) -> dict[str, str]:
        return {"ok": q}

    instrument_app(app, provider)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/api/v1/search", params={"q": "my secret plan"})).is_success
        await client.get("/healthz")

    [span] = exporter.get_finished_spans()  # one request span; health checks untraced
    values = [str(v) for v in (span.attributes or {}).values()]
    assert values, "the request span should carry HTTP attributes"
    assert not any("secret" in v for v in values), span.attributes
