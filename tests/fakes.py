"""Test doubles for the ports: deterministic, instant, no network, no model."""

import hashlib
import math
import re
from collections.abc import AsyncIterator, Sequence

from documind.domain.models import SourceDocument, Usage
from documind.ports import LLMUnavailable

_WORD = re.compile(r"[a-z0-9]+")


class HashEmbedder:
    """Bag-of-words hashed into 384 buckets, unit length. Texts that share words
    get similar vectors: enough to test retrieval logic without a real model."""

    dimensions = 384

    def __init__(self) -> None:
        self.calls = 0

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for word in _WORD.findall(text.lower()):
            bucket = int(hashlib.md5(word.encode(), usedforsecurity=False).hexdigest(), 16)
            vector[bucket % self.dimensions] += 1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]


class FakeLLM:
    def __init__(self, reply: str = "Scale out happens at 80% CPU [1].") -> None:
        self.reply = reply
        self.prompts: list[str] = []
        self.error: LLMUnavailable | None = None

    async def generate(self, system: str, prompt: str) -> tuple[str, Usage]:
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return self.reply, Usage(input_tokens=len(prompt) // 4, output_tokens=len(self.reply) // 4)


class FakeSource:
    def __init__(self, documents: list[SourceDocument]) -> None:
        self.documents = documents

    async def published(self) -> AsyncIterator[SourceDocument]:
        for document in self.documents:
            yield document


class FakeCache:
    """Dict-backed AnswerCache. `down=True` behaves like the Redis adapter
    when Redis is unreachable: misses, ignored writes, generation -1."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.gen = 0
        self.down = False

    async def get(self, key: str) -> str | None:
        return None if self.down else self.data.get(key)

    async def put(self, key: str, value: str) -> None:
        if not self.down:
            self.data[key] = value

    async def generation(self) -> int:
        return -1 if self.down else self.gen

    async def bump_generation(self) -> None:
        self.gen += 1


class FakeLimiter:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.counts: dict[str, int] = {}

    async def hit(self, client: str) -> int | None:
        self.counts[client] = self.counts.get(client, 0) + 1
        return None if self.counts[client] <= self.limit else 30
