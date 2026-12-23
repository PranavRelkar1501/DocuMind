"""Answer cache: hits skip the LLM, and a changed index never serves stale answers."""

from dataclasses import replace

from documind.adapters.pg_store import PostgresChunkStore
from documind.container import Container
from documind.services.ask import cache_key, normalize
from tests.conftest import CORPUS
from tests.fakes import FakeCache, FakeLLM, FakeSource, HashEmbedder

QUESTION = "When does the daemon scale out on CPU?"


def _container(store: PostgresChunkStore, cache: FakeCache) -> Container:
    embedder = HashEmbedder()
    return Container(
        store=store,
        document_embedder=embedder,
        query_embedder=embedder,
        source=FakeSource(list(CORPUS)),
        llm=FakeLLM("Above 80 percent [1]."),
        admin_key="k" * 32,
        min_similarity=0.2,
        cache=cache,
        model="model-a",
    )


def _llm(c: Container) -> FakeLLM:
    assert isinstance(c.llm, FakeLLM)
    return c.llm


async def test_repeat_question_is_served_from_cache(store: PostgresChunkStore) -> None:
    c = _container(store, FakeCache())
    await c.sync()
    answerer = c.answerer()
    assert answerer is not None

    first = await answerer.ask(QUESTION)
    again = await answerer.ask("  when does the daemon scale out on cpu ")
    assert (first.cached, again.cached) == (False, True)
    assert len(_llm(c).prompts) == 1  # the second one cost nothing
    assert again.text == first.text
    assert [h.slug for h in again.citations] == [h.slug for h in first.citations]

    await answerer.ask(QUESTION, sources=3)  # different scope: a separate entry
    assert len(_llm(c).prompts) == 2


async def test_reindex_invalidates_only_when_something_changed(store: PostgresChunkStore) -> None:
    cache = FakeCache()
    c = _container(store, cache)
    await c.sync()
    assert cache.gen == 1
    await c.sync()  # nothing changed: cached answers are still right
    assert cache.gen == 1

    answerer = c.answerer()
    assert answerer is not None
    await answerer.ask(QUESTION)
    assert isinstance(c.source, FakeSource)
    c.source.documents[0] = replace(
        CORPUS[0],
        body="# Thresholds\n\nThe daemon scales out when forecast CPU exceeds 70 percent.",
        version=2,
    )
    await c.sync()
    again = await answerer.ask(QUESTION)
    assert again.cached is False  # the docs changed, so the old answer may be wrong
    assert len(_llm(c).prompts) == 2


async def test_refusals_are_not_cached_and_a_dead_cache_still_answers(
    store: PostgresChunkStore,
) -> None:
    cache = FakeCache()
    c = _container(store, cache)
    await c.sync()
    answerer = c.answerer()
    assert answerer is not None

    refused = await answerer.ask("zebra migration patterns in antarctica")
    assert refused.answered is False
    assert cache.data == {}

    cache.down = True
    answer = await answerer.ask(QUESTION)
    assert answer.answered is True
    assert answer.cached is False


def test_cache_key_separates_model_generation_and_scope() -> None:
    base = cache_key(1, "m", "Q?", None, 5)
    assert base == cache_key(1, "m", " q ", None, 5)
    assert (
        len(
            {
                base,
                *(
                    cache_key(*a)
                    for a in [
                        (2, "m", "Q?", None, 5),
                        (1, "other", "Q?", None, 5),
                        (1, "m", "Q?", "space", 5),
                        (1, "m", "Q?", None, 3),
                    ]
                ),
            }
        )
        == 5
    )
    assert normalize("What's  the\ncooldown??") == "what's the cooldown"
