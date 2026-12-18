"""Retrieval-augmented answering: hybrid search, a relevance gate, then the LLM."""

from dataclasses import dataclass, replace

from documind.domain.fusion import reciprocal_rank_fusion
from documind.domain.models import Answer, Hit
from documind.domain.prompt import NOT_FOUND, SYSTEM_PROMPT, build_user_prompt, cited_hits
from documind.ports import LLM, ChunkStore, Embedder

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
        [embedding] = await self.embedder.embed([query])
        by_vector = await self.store.vector_search(embedding, CANDIDATES, space)
        by_keyword = await self.store.keyword_search(query, embedding, CANDIDATES, space)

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


@dataclass
class Answerer:
    retriever: Retriever
    llm: LLM

    async def ask(self, question: str, space: str | None = None, sources: int = 5) -> Answer:
        hits = await self.retriever.search(question, sources, space)
        if not hits:
            # Nothing relevant: refuse without calling the model. Cheaper, and
            # an LLM given no sources is exactly when it makes things up.
            return Answer(text=NOT_FOUND, answered=False)
        text, usage = await self.llm.generate(SYSTEM_PROMPT, build_user_prompt(question, hits))
        text = text.strip()
        citations = cited_hits(text, hits)
        answered = NOT_FOUND.rstrip(".") not in text and bool(citations)
        return Answer(text=text, citations=citations, answered=answered, usage=usage)
