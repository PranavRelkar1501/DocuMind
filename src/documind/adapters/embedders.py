"""Embedder on a small local model (fastembed + ONNX Runtime, CPU only).

bge-small-en-v1.5: 384 dimensions, ~65 MB on disk, ~280 MB RAM, ~0.5 s for 32
passages on a laptop CPU. Free, private (text never leaves the machine), no
rate limit. See docs/adr/0002 for the alternatives.
"""

from collections.abc import Sequence

import anyio.to_thread

_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class FastEmbedEmbedder:
    dimensions = 384

    def __init__(self, model: str, cache_dir: str | None = None, threads: int = 2) -> None:
        from fastembed import TextEmbedding  # heavy import: only when really used

        self._model = TextEmbedding(model, cache_dir=cache_dir, threads=threads)

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        # The model is CPU-bound and synchronous; run it on a worker thread so
        # the event loop keeps serving other requests meanwhile.
        return await anyio.to_thread.run_sync(self._embed, list(texts))

    def _embed(self, texts: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._model.embed(texts)]


class QueryEmbedder:
    """bge models are trained with an instruction prefix on the *query* side
    only; documents are embedded as they are."""

    def __init__(self, inner: FastEmbedEmbedder) -> None:
        self._inner = inner
        self.dimensions = inner.dimensions

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return await self._inner.embed([_QUERY_PREFIX + t for t in texts])
