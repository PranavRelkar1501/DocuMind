"""Ports: what the services need from the outside world, as Protocols.

Each has a real adapter in adapters/ and a fake in tests/fakes.py, so the
services are tested without a model, an API key or the CMS running.
"""

from collections.abc import AsyncIterator, Sequence
from typing import Protocol

from documind.domain.models import Chunk, Hit, SourceDocument, Usage


class Embedder(Protocol):
    dimensions: int

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """One unit-length vector per text, in order."""
        ...


class LLM(Protocol):
    async def generate(self, system: str, prompt: str) -> tuple[str, Usage]: ...


class LLMUnavailable(Exception):
    """The model can't answer right now (rate limit, outage, timeout)."""

    def __init__(
        self, message: str, retry_after: int | None = None, *, transient: bool = False
    ) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.transient = transient  # worth retrying (timeout, 5xx, rate limit)


class DocumentSource(Protocol):
    def published(self) -> AsyncIterator[SourceDocument]: ...


class ChunkStore(Protocol):
    async def stored_hashes(self) -> dict[tuple[str, str], str]:
        """(space, slug) -> content hash of every indexed document."""
        ...

    async def replace_document(
        self,
        document: SourceDocument,
        content_hash: str,
        chunks: Sequence[Chunk],
        embeddings: Sequence[Sequence[float]],
    ) -> None:
        """Atomically swap in a document's new chunks."""
        ...

    async def delete_documents(self, keys: Sequence[tuple[str, str]]) -> None: ...

    async def vector_search(
        self, embedding: Sequence[float], limit: int, space: str | None
    ) -> list[Hit]: ...

    async def keyword_search(
        self, query: str, embedding: Sequence[float], limit: int, space: str | None
    ) -> list[Hit]:
        """Full-text matches; each hit also carries its cosine similarity to `embedding`."""
        ...


class AnswerCache(Protocol):
    """Answers keyed by an opaque string. A cache, so every method may fail
    quietly: the caller must work the same, only slower, without it."""

    async def get(self, key: str) -> str | None: ...

    async def put(self, key: str, value: str) -> None: ...

    async def generation(self) -> int:
        """Bumped whenever the index changes; part of every key, so a re-index
        makes old answers unreachable without deleting anything."""
        ...

    async def bump_generation(self) -> None: ...


class RateLimiter(Protocol):
    async def hit(self, client: str) -> int | None:
        """Count one request. None if allowed, else seconds until the next is."""
        ...
