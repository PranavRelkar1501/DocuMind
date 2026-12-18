"""Retrieval eval: index evals/corpus with the real embedding model, ask every
question in questions.yaml, and score the results. Uses no LLM, so it is
free and runs in CI.

    python -m evals.run_retrieval            # report + gate (exit 1 below target)
    python -m evals.run_retrieval --sweep    # also try other relevance thresholds

Metrics
- hit@1:     the first result is a relevant document
- recall@5:  a relevant document is somewhere in the top 5
- MRR:       mean of 1/rank of the first relevant result (1.0 = always first)
- rejection: share of unanswerable questions that got no results at all
"""

import argparse
import asyncio
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from documind.adapters.embedders import FastEmbedEmbedder, QueryEmbedder
from documind.adapters.file_source import FileSource
from documind.adapters.pg_store import PostgresChunkStore
from documind.services.ask import DEFAULT_MIN_SIMILARITY as DEFAULT_THRESHOLD
from documind.services.ask import Retriever
from documind.services.ingest import sync

HERE = Path(__file__).parent
TARGETS = {"recall@5": 0.90, "rejection": 0.80}
DEFAULT_URL = "postgresql+asyncpg://documind:documind-dev-only@127.0.0.1:55433/documind_test"


@dataclass
class Scores:
    threshold: float
    hit_at_1: float
    recall_at_5: float
    mrr: float
    rejection: float
    misses: list[str]


async def score(retriever: Retriever, questions: dict[str, list]) -> Scores:  # type: ignore[type-arg]
    hits1 = recall5 = 0
    reciprocal = 0.0
    misses: list[str] = []
    answerable = questions["answerable"]
    for item in answerable:
        slugs = [h.slug for h in await retriever.search(item["q"], limit=5)]
        rank = next((i for i, s in enumerate(slugs, 1) if s in item["relevant"]), None)
        hits1 += rank == 1
        recall5 += rank is not None
        reciprocal += 1 / rank if rank else 0.0
        if rank is None:
            misses.append(f"MISS  {item['q']}  -> {slugs[:3]}")
    rejected = 0
    for q in questions["unanswerable"]:
        found = await retriever.search(q, limit=5)
        rejected += not found
        if found:
            misses.append(f"LEAK  {q}  -> {found[0].slug} ({found[0].similarity})")
    n = len(answerable)
    return Scores(
        retriever.min_similarity,
        hits1 / n,
        recall5 / n,
        reciprocal / n,
        rejected / len(questions["unanswerable"]),
        misses,
    )


async def main(sweep: bool) -> int:
    url = os.environ.get("DOCUMIND_EVAL_DATABASE_URL", DEFAULT_URL)
    config = Config("alembic.ini")
    config.attributes.update(database_url=url, configure_logger=False)
    await asyncio.to_thread(command.upgrade, config, "head")

    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE documents, chunks CASCADE"))
    store = PostgresChunkStore(async_sessionmaker(engine, expire_on_commit=False))
    embedder = FastEmbedEmbedder(
        "BAAI/bge-small-en-v1.5", os.environ.get("DOCUMIND_EMBEDDING_CACHE_DIR")
    )
    report = await sync(FileSource("aegisscale", (HERE / "corpus").glob("*.md")), store, embedder)
    print(f"indexed {report.added} documents, {report.chunks} chunks\n")

    questions = yaml.safe_load((HERE / "questions.yaml").read_text())
    thresholds = [0.50, 0.55, 0.60, 0.65, 0.70] if sweep else [DEFAULT_THRESHOLD]
    print("| min_similarity | hit@1 | recall@5 | MRR | rejection |")
    print("|---|---|---|---|---|")
    results = []
    for threshold in thresholds:
        s = await score(Retriever(store, QueryEmbedder(embedder), threshold), questions)
        results.append(s)
        print(
            f"| {threshold:.2f} | {s.hit_at_1:.2f} | {s.recall_at_5:.2f} | {s.mrr:.2f} | {s.rejection:.2f} |"
        )
    await engine.dispose()

    chosen = next(s for s in results if s.threshold == DEFAULT_THRESHOLD)
    print("\n" + "\n".join(chosen.misses or ["no misses"]))
    failed = chosen.recall_at_5 < TARGETS["recall@5"] or chosen.rejection < TARGETS["rejection"]
    print(f"\n{'FAIL' if failed else 'PASS'} (targets: {TARGETS})")
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sweep", action="store_true")
    sys.exit(asyncio.run(main(parser.parse_args().sweep)))
