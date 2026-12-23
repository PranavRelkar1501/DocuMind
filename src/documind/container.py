"""Composition root: the one place that picks real adapters and wires them in.
Tests build the same object from fakes instead."""

import secrets
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from documind.ports import LLM, AnswerCache, ChunkStore, DocumentSource, Embedder, RateLimiter
from documind.services.ask import DEFAULT_MIN_SIMILARITY, Answerer, Retriever
from documind.services.ingest import SyncReport, sync
from documind.settings import Settings
from documind.telemetry import tracer


@dataclass
class Container:
    store: ChunkStore
    document_embedder: Embedder
    query_embedder: Embedder
    source: DocumentSource
    llm: LLM | None
    admin_key: str
    min_similarity: float = DEFAULT_MIN_SIMILARITY
    chunk_max_chars: int = 1200
    cache: AnswerCache | None = None
    rate_limiter: RateLimiter | None = None
    model: str = ""
    closers: list[object] = field(default_factory=list)

    @property
    def retriever(self) -> Retriever:
        return Retriever(self.store, self.query_embedder, self.min_similarity)

    def answerer(self) -> Answerer | None:
        if self.llm is None:
            return None
        return Answerer(self.retriever, self.llm, self.cache, self.model)

    async def sync(self) -> SyncReport:
        with tracer.start_as_current_span("sync") as span:
            report = await sync(
                self.source, self.store, self.document_embedder, self.chunk_max_chars
            )
            span.set_attributes({f"documind.sync.{k}": v for k, v in report.__dict__.items()})
        if self.cache and (report.added or report.updated or report.removed):
            await self.cache.bump_generation()  # answers from the old index are now stale
        return report

    def is_admin(self, key: str | None) -> bool:
        # Constant-time comparison: response timing can't leak the key byte by byte.
        return key is not None and secrets.compare_digest(key, self.admin_key)


def make_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url.get_secret_value(), pool_size=5, pool_pre_ping=True
    )


def build(settings: Settings, engine: AsyncEngine) -> Container:
    from documind.adapters.cms_source import CmsSource
    from documind.adapters.embedders import FastEmbedEmbedder, QueryEmbedder
    from documind.adapters.gemini import GeminiLLM
    from documind.adapters.pg_store import PostgresChunkStore
    from documind.adapters.redis_cache import RedisAnswerCache, RedisRateLimiter, connect

    embedder = FastEmbedEmbedder(settings.embedding_model, settings.embedding_cache_dir)
    source = CmsSource(settings.cms_url)
    llm = (
        GeminiLLM(settings.gemini_api_key.get_secret_value(), settings.gemini_model)
        if settings.gemini_api_key
        else None
    )
    redis = connect(settings.redis_url) if settings.redis_url else None
    cache = RedisAnswerCache(redis, settings.answer_cache_ttl_s) if redis else None
    limiter = RedisRateLimiter(redis, settings.ask_rate_limit_per_minute) if redis else None
    return Container(
        store=PostgresChunkStore(async_sessionmaker(engine, expire_on_commit=False)),
        document_embedder=embedder,
        query_embedder=QueryEmbedder(embedder),
        source=source,
        llm=llm,
        admin_key=settings.admin_key.get_secret_value(),
        min_similarity=settings.min_similarity,
        chunk_max_chars=settings.chunk_max_chars,
        cache=cache,
        rate_limiter=limiter,
        model=settings.gemini_model,
        closers=[source, *([llm] if llm else []), *([cache] if cache else [])],
    )
