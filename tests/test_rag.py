"""Sync and retrieval against real Postgres + pgvector, with fake models."""

from dataclasses import replace

from documind.adapters.pg_store import PostgresChunkStore
from documind.domain.prompt import NOT_FOUND
from documind.services.ask import Answerer, Retriever
from documind.services.ingest import sync
from tests.conftest import CORPUS
from tests.fakes import FakeLLM, FakeSource, HashEmbedder


async def test_sync_adds_skips_updates_and_removes(store: PostgresChunkStore) -> None:
    source, embedder = FakeSource(list(CORPUS)), HashEmbedder()
    first = await sync(source, store, embedder)
    assert (first.added, first.updated, first.unchanged, first.removed) == (3, 0, 0, 0)
    assert first.chunks == 5

    calls = embedder.calls
    again = await sync(source, store, embedder)
    assert (again.added, again.unchanged) == (0, 3)
    assert embedder.calls == calls  # unchanged documents are not re-embedded

    edited = replace(CORPUS[0], body="# Thresholds\n\nNow 70 percent.", version=2)
    source.documents = [edited, CORPUS[2]]  # one edited, one unpublished
    changed = await sync(source, store, embedder)
    assert (changed.updated, changed.unchanged, changed.removed) == (1, 1, 1)
    assert set(await store.stored_hashes()) == {
        ("aegisscale", "scaling-policy"),
        ("documind", "redpanda"),
    }


async def test_hybrid_search_finds_the_right_chunk(store: PostgresChunkStore) -> None:
    embedder = HashEmbedder()
    await sync(FakeSource(list(CORPUS)), store, embedder)
    retriever = Retriever(store, embedder, min_similarity=0.2)

    hits = await retriever.search("when does the daemon scale out on CPU?")
    assert hits[0].slug == "scaling-policy"
    assert hits[0].heading == "Scaling policy > Thresholds"

    only_documind = await retriever.search("kafka protocol", space="documind")
    assert {h.space for h in only_documind} == {"documind"}


async def test_irrelevant_question_is_refused_without_calling_the_llm(
    store: PostgresChunkStore,
) -> None:
    embedder, llm = HashEmbedder(), FakeLLM()
    await sync(FakeSource(list(CORPUS)), store, embedder)
    answerer = Answerer(Retriever(store, embedder, min_similarity=0.5), llm)

    answer = await answerer.ask("recipe for banana bread")
    assert answer.answered is False
    assert answer.text == NOT_FOUND
    assert llm.prompts == []  # no tokens spent, no quota used


async def test_answer_carries_only_the_sources_it_cites(store: PostgresChunkStore) -> None:
    embedder, llm = HashEmbedder(), FakeLLM("It scales out above 80 percent CPU [1].")
    await sync(FakeSource(list(CORPUS)), store, embedder)
    answer = await Answerer(Retriever(store, embedder, 0.2), llm).ask("daemon scale out CPU")

    assert answer.answered is True
    assert [h.slug for h in answer.citations] == ["scaling-policy"]
    # Citation [1] refers to the first source in the prompt the model was given.
    assert llm.prompts[0].startswith("Sources:\n\n[1] Scaling policy (Scaling policy > ")


async def test_a_model_that_says_it_does_not_know_is_not_answered(
    store: PostgresChunkStore,
) -> None:
    embedder, llm = HashEmbedder(), FakeLLM(NOT_FOUND)
    await sync(FakeSource(list(CORPUS)), store, embedder)
    answer = await Answerer(Retriever(store, embedder, 0.2), llm).ask("daemon cooldown")
    assert answer.answered is False


async def test_a_keyword_match_alone_does_not_pass_the_relevance_gate(
    store: PostgresChunkStore,
) -> None:
    """Regression: "give me a recipe" matched a doc on the word "give" and was
    returned as relevant. Keyword hits now face the same similarity gate."""
    embedder = HashEmbedder()
    await sync(FakeSource(list(CORPUS)), store, embedder)
    strict = Retriever(store, embedder, min_similarity=0.9)
    assert await strict.search("daemon bananas pancakes waffles") == []
