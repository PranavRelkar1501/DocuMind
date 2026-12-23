"""Retrieval-augmented answering: hybrid search, a relevance gate, then the LLM."""

import hashlib
import json
import re
from dataclasses import asdict, dataclass, replace

from documind.domain.fusion import reciprocal_rank_fusion
from documind.domain.models import Answer, Hit, Usage
from documind.domain.prompt import NOT_FOUND, SYSTEM_PROMPT, build_user_prompt, cited_hits
from documind.ports import LLM, AnswerCache, ChunkStore, Embedder
from documind.telemetry import tracer

CANDIDATES = 20  # per search, before fusion
# Cosine similarity below which a hit is noise. Chosen with the eval set
# (python -m evals.run_retrieval --sweep): see docs/adr/0003.
DEFAULT_MIN_SIMILARITY = 0.55


@dataclass
class Retriever:
    store: ChunkStore
    embedder: Embedder
    min_similarity: float = DEFAULT_MIN_SIMILARITY

    async def search(self, query: str, limit: int = 5, space: str | None = None) -> list[Hit]:
        """Hybrid search: vector (meaning) + keyword (exact terms), fused by rank.
        Only hits that pass the relevance gate are returned."""
        with tracer.start_as_current_span("retrieve") as span:
            span.set_attribute("documind.space", space or "*")
            results = await self._search(query, limit, space)
            span.set_attribute("documind.hits", len(results))
            if results and results[0].similarity is not None:
                span.set_attribute("documind.top_similarity", round(results[0].similarity, 3))
            return results

    async def _search(self, query: str, limit: int, space: str | None) -> list[Hit]:
        with tracer.start_as_current_span("embed_query"):
            [embedding] = await self.embedder.embed([query])
        with tracer.start_as_current_span("vector_search") as span:
            by_vector = await self.store.vector_search(embedding, CANDIDATES, space)
            span.set_attribute("documind.candidates", len(by_vector))
        with tracer.start_as_current_span("keyword_search") as span:
            by_keyword = await self.store.keyword_search(query, embedding, CANDIDATES, space)
            span.set_attribute("documind.candidates", len(by_keyword))

        hits = {h.chunk_id: h for h in [*by_keyword, *by_vector]}
        similarity = {chunk_id: h.similarity or 0.0 for chunk_id, h in hits.items()}

        def relevant(chunk_id: str) -> bool:
            # One gate for every hit. Keyword search still earns its place: it
            # finds exact terms (names, error codes) vector search can rank low,
            # and agreement between the two lifts a hit in the fused ranking.
            return similarity[chunk_id] >= self.min_similarity

        fused = reciprocal_rank_fusion(
            [[h.chunk_id for h in by_vector], [h.chunk_id for h in by_keyword]]
        )
        results: list[Hit] = []
        for chunk_id, score in fused:
            if relevant(chunk_id):
                hit = hits[chunk_id]
                results.append(replace(hit, score=score, similarity=similarity.get(chunk_id)))
            if len(results) == limit:
                break
        return results


def normalize(question: str) -> str:
    """ "What's the cooldown?" and "what's the  cooldown" are one cache entry."""
    return re.sub(r"\s+", " ", question.lower()).strip(" ?!.")


def cache_key(generation: int, model: str, question: str, space: str | None, sources: int) -> str:
    material = json.dumps([generation, model, normalize(question), space, sources])
    return hashlib.sha256(material.encode()).hexdigest()


def _dump(answer: Answer) -> str:
    return json.dumps(asdict(answer))


def _load(raw: str) -> Answer:
    data = json.loads(raw)
    return Answer(
        text=data["text"],
        citations=[Hit(**h) for h in data["citations"]],
        answered=data["answered"],
        usage=Usage(**data["usage"]),
        cached=True,
    )


@dataclass
class Answerer:
    retriever: Retriever
    llm: LLM
    cache: AnswerCache | None = None
    model: str = ""  # part of the cache key: a new model must not serve old answers

    async def ask(self, question: str, space: str | None = None, sources: int = 5) -> Answer:
        with tracer.start_as_current_span("ask") as span:
            answer = await self._ask_cached(question, space, sources)
            span.set_attributes(
                {
                    "documind.cached": answer.cached,
                    "documind.answered": answer.answered,
                    "documind.citations": len(answer.citations),
                }
            )
            return answer

    async def _ask_cached(self, question: str, space: str | None, sources: int) -> Answer:
        if self.cache is None:
            return await self._answer(question, space, sources)
        with tracer.start_as_current_span("cache.lookup") as span:
            key = cache_key(await self.cache.generation(), self.model, question, space, sources)
            raw = await self.cache.get(key)
            span.set_attribute("documind.cache_hit", raw is not None)
        if raw:
            return _load(raw)
        answer = await self._answer(question, space, sources)
        if answer.usage.input_tokens or answer.usage.output_tokens:
            # Only answers the LLM produced are worth caching: a refusal from the
            # relevance gate costs nothing to recompute.
            with tracer.start_as_current_span("cache.store"):
                await self.cache.put(key, _dump(answer))
        return answer

    async def _answer(self, question: str, space: str | None, sources: int) -> Answer:
        hits = await self.retriever.search(question, sources, space)
        if not hits:
            # Nothing relevant: refuse without calling the model. Cheaper, and
            # an LLM given no sources is exactly when it makes things up.
            return Answer(text=NOT_FOUND, answered=False)
        # Attribute names follow the OpenTelemetry GenAI semantic conventions,
        # so trace backends that understand LLM calls can chart tokens per model.
        with tracer.start_as_current_span(f"chat {self.model}") as span:
            span.set_attributes(
                {"gen_ai.operation.name": "chat", "gen_ai.request.model": self.model}
            )
            text, usage = await self.llm.generate(SYSTEM_PROMPT, build_user_prompt(question, hits))
            span.set_attributes(
                {
                    "gen_ai.usage.input_tokens": usage.input_tokens,
                    "gen_ai.usage.output_tokens": usage.output_tokens,
                }
            )
        text = text.strip()
        citations = cited_hits(text, hits)
        answered = NOT_FOUND.rstrip(".") not in text and bool(citations)
        return Answer(text=text, citations=citations, answered=answered, usage=usage)
