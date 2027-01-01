"""Answer eval: ask every question through the real /ask path (hybrid search,
relevance gate, Gemini, citation parsing) and grade the answers. Uses the LLM,
so it spends free-tier quota (about one request per question that passes the
gate); not run in CI.

    python -m evals.run_answers --model gemini-3-flash-preview                     # everything
    python -m evals.run_answers --model gemini-3-flash-preview --limit 12          # first 12
    python -m evals.run_answers --model gemini-3-flash-preview --start 10 --limit 12

Deterministic checks only, no LLM judge (a judge has its own biases and
costs quota):

answerable questions
- answered:      not "I don't know", and at least one valid citation
- right source:  a cited source is one of the question's relevant documents
- fully cited:   every sentence (4+ words) carries a [n] citation
- no invented:   no [n] beyond the sources the model was given
- grounded:      every number in the answer appears in a source it cites
                 (digits only: "three replicas" is not checked)
unanswerable questions and traps
- refused:       says it doesn't know, whether the relevance gate stopped it
                 (no LLM call) or the model declined
"""

import argparse
import asyncio
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from documind.adapters.embedders import FastEmbedEmbedder, QueryEmbedder
from documind.adapters.file_source import FileSource
from documind.adapters.gemini import GeminiLLM
from documind.adapters.pg_store import PostgresChunkStore
from documind.domain.models import Answer, Hit
from documind.ports import LLMUnavailable
from documind.services.ask import Answerer, Retriever
from documind.services.ingest import sync
from documind.settings import Settings
from evals.run_retrieval import DEFAULT_URL

HERE = Path(__file__).parent
SOURCES = 5
_CITATION = re.compile(r"\[(\d{1,3})\]")
_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z`*(\"'])")


def sentences(answer: str) -> list[str]:
    """Claims to check for a citation: lines, then sentences, 4+ words each.
    A trailing citation belongs to the sentence before it."""
    out = []
    for line in answer.splitlines():
        line = line.strip().lstrip("-*• ").strip()
        if not line or line.endswith(":"):
            continue  # blank, or a lead-in like "It does three things:"
        out += [s for s in _SENTENCE.split(line) if len(s.split()) >= 4]
    return out


def numbers(text_: str) -> set[str]:
    """Numbers stated in the answer, without the [n] citation markers."""
    return {n.replace(",", "") for n in _NUMBER.findall(_CITATION.sub(" ", text_))}


@dataclass
class Graded:
    kind: str  # answerable | unanswerable | trap
    question: str
    answer: str
    checks: dict[str, bool] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    llm_called: bool = False
    tokens: int = 0
    no_answer: bool = False  # quota or outage: not scored


def grade_answerable(
    question: str, relevant: list[str], answer: Answer, given: list[Hit]
) -> Graded:
    g = Graded("answerable", question, answer.text, llm_called=bool(answer.usage.input_tokens))
    cited = {h.slug for h in answer.citations}
    claims = sentences(answer.text)
    uncited = [s for s in claims if not _CITATION.search(s)]
    invented = sorted(
        {int(n) for n in _CITATION.findall(answer.text)} - set(range(1, len(given) + 1))
    )
    evidence = " ".join(f"{h.title} {h.heading} {h.text}" for h in answer.citations)
    ungrounded = sorted(n for n in numbers(answer.text) if n not in numbers(evidence))

    g.checks = {
        "answered": answer.answered,
        "right_source": bool(cited & set(relevant)),
        "fully_cited": answer.answered and not uncited,
        "no_invented": not invented,
        "grounded": not ungrounded,
    }
    if not g.checks["right_source"]:
        g.notes.append(f"cited {sorted(cited) or 'nothing'}, wanted one of {relevant}")
    g.notes += [f"uncited: {s[:90]}" for s in uncited]
    if invented:
        g.notes.append(f"invented citations {invented} (given {len(given)} sources)")
    if ungrounded:
        g.notes.append(f"numbers not in cited sources: {ungrounded}")
    g.tokens = answer.usage.input_tokens + answer.usage.output_tokens
    return g


def grade_refusal(kind: str, question: str, answer: Answer) -> Graded:
    g = Graded(kind, question, answer.text, llm_called=bool(answer.usage.input_tokens))
    g.checks = {"refused": not answer.answered}
    if answer.answered:
        g.notes.append(f"answered it: {answer.text[:120]}")
    g.notes.append("gate refused (no LLM call)" if not g.llm_called else "model decided")
    g.tokens = answer.usage.input_tokens + answer.usage.output_tokens
    return g


async def ask(answerer: Answerer, question: str) -> Answer | None:
    try:
        return await answerer.ask(question, sources=SOURCES)
    except LLMUnavailable as err:
        print(f"      no answer: {err}")
        return None


def summary(rows: list[Graded]) -> list[str]:
    def rate(kind: str, check: str) -> str:
        scored = [g for g in rows if g.kind == kind and not g.no_answer]
        ok = sum(g.checks.get(check, False) for g in scored)
        return f"{ok}/{len(scored)}" if scored else "-"

    lines = ["| Check | Result |", "|---|---|"]
    for check in ("answered", "right_source", "fully_cited", "no_invented", "grounded"):
        lines.append(f"| answerable: {check} | {rate('answerable', check)} |")
    lines.append(f"| unanswerable: refused | {rate('unanswerable', 'refused')} |")
    lines.append(f"| traps: refused | {rate('trap', 'refused')} |")
    calls = sum(g.llm_called for g in rows)
    skipped = sum(g.no_answer for g in rows)
    lines.append(
        f"\n{len(rows)} questions, {calls} LLM calls, {sum(g.tokens for g in rows):,} tokens"
        + (f", {skipped} with no answer (quota/outage, not scored)" if skipped else "")
    )
    return lines


async def main(args: argparse.Namespace) -> int:
    settings = Settings()  # reads DOCUMIND_* and .env
    if settings.gemini_api_key is None:
        raise SystemExit("Set DOCUMIND_GEMINI_API_KEY")
    model = args.model or settings.gemini_model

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
    await sync(FileSource("aegisscale", (HERE / "corpus").glob("*.md")), store, embedder)
    retriever = Retriever(store, QueryEmbedder(embedder))
    llm = GeminiLLM(settings.gemini_api_key.get_secret_value(), model)
    answerer = Answerer(retriever, llm, cache=None, model=model)

    questions: dict[str, Any] = yaml.safe_load((HERE / "questions.yaml").read_text())
    end = args.start + args.limit if args.limit else None
    answerable = questions["answerable"][args.start : end]
    todo: list[tuple[str, str, list[str]]] = [
        *[("answerable", q["q"], q["relevant"]) for q in answerable],
        *[("unanswerable", q, []) for q in questions["unanswerable"]],
        *[("trap", q, []) for q in questions["traps"]],
    ]

    rows: list[Graded] = []
    try:
        for kind, question, relevant in todo:
            given = await retriever.search(question, SOURCES)
            answer = await ask(answerer, question)
            if answer is None:
                rows.append(Graded(kind, question, "", no_answer=True))
                continue
            g = (
                grade_answerable(question, relevant, answer, given)
                if kind == "answerable"
                else grade_refusal(kind, question, answer)
            )
            rows.append(g)
            mark = "PASS" if all(g.checks.values()) else "FAIL"
            print(f"{mark}  [{kind}] {question}")
            for note in g.notes:
                print(f"      {note}")
            if g.llm_called and args.pause:
                await asyncio.sleep(args.pause)  # stay inside the per-minute quota
    finally:
        await llm.aclose()
        await engine.dispose()

    print(f"\nmodel {model}\n" + "\n".join(summary(rows)))
    out = HERE / "results" / f"{datetime.now(UTC):%Y%m%d-%H%M%S}-answers-{model}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps([asdict(g) for g in rows], indent=1))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", help="Gemini model (default: DOCUMIND_GEMINI_MODEL)")
    parser.add_argument("--limit", type=int, help="only the first N answerable questions")
    parser.add_argument("--start", type=int, default=0, help="skip the first N answerable")
    # 5 s ran into the free tier's per-minute limit: 12 s keeps under it.
    parser.add_argument("--pause", type=float, default=12.0, help="seconds after each LLM call")
    sys.exit(asyncio.run(main(parser.parse_args())))
