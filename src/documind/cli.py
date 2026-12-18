"""Command line: `python -m documind.cli sync` and `python -m documind.cli ask "question"`."""

import argparse
import asyncio

from documind.container import build, make_engine
from documind.settings import get_settings


async def _run(args: argparse.Namespace) -> None:
    settings = get_settings()
    engine = make_engine(settings)
    container = build(settings, engine)
    try:
        if args.command == "sync":
            print(await container.sync())
        elif args.command == "search":
            for hit in await container.retriever.search(args.query, args.limit, args.space):
                print(f"{hit.similarity or 0:.3f}  {hit.space}/{hit.slug}  {hit.heading}")
        else:
            answerer = container.answerer()
            if answerer is None:
                raise SystemExit("Set DOCUMIND_GEMINI_API_KEY to use ask")
            answer = await answerer.ask(args.question, args.space)
            print(answer.text, "\n")
            for i, hit in enumerate(answer.citations, start=1):
                print(f"[{i}] {hit.space}/{hit.slug} - {hit.heading}")
    finally:
        for closer in container.closers:
            await closer.aclose()  # type: ignore[attr-defined]
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="documind")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("sync", help="index published CMS content")
    search = sub.add_parser("search", help="retrieval only, no LLM")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=5)
    search.add_argument("--space")
    ask = sub.add_parser("ask", help="answer with citations")
    ask.add_argument("question")
    ask.add_argument("--space")
    asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    main()
