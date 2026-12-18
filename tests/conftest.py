"""Postgres-backed tests run against a real pgvector database (vector search
and full-text search can't be faked faithfully). The schema comes from the
migrations, so they are tested on every run.

Locally: docker compose up -d db (or any pgvector Postgres), then pytest.
"""

import os
from collections.abc import AsyncIterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from documind.adapters.pg_store import PostgresChunkStore
from documind.domain.models import SourceDocument

DATABASE_URL = os.environ.get(
    "DOCUMIND_TEST_DATABASE_URL",
    "postgresql+asyncpg://documind:documind-dev-only@127.0.0.1:55433/documind_test",
)


@pytest.fixture(scope="session")
def _schema() -> None:
    config = Config("alembic.ini")
    config.attributes["database_url"] = DATABASE_URL
    config.attributes["configure_logger"] = False
    command.downgrade(config, "base")
    command.upgrade(config, "head")


@pytest.fixture(scope="session")
async def engine(_schema: None) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(DATABASE_URL)
    yield engine
    await engine.dispose()


@pytest.fixture
async def store(engine: AsyncEngine) -> AsyncIterator[PostgresChunkStore]:
    yield PostgresChunkStore(async_sessionmaker(engine, expire_on_commit=False))
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE documents, chunks CASCADE"))


def doc(
    slug: str, title: str, body: str, space: str = "aegisscale", version: int = 1
) -> SourceDocument:
    return SourceDocument(space=space, slug=slug, title=title, body=body, version=version)


CORPUS = [
    doc(
        "scaling-policy",
        "Scaling policy",
        "# Thresholds\n\nThe daemon scales out when forecast CPU exceeds 80 percent.\n\n"
        "# Cooldown\n\nAfter a scale out the daemon waits five minutes before acting again.",
    ),
    doc(
        "memory-leak-runbook",
        "Memory leak runbook",
        "# Symptoms\n\nThe auth service memory grows steadily until the container is killed.\n\n"
        "# Fix\n\nRestart the auth service pod and capture a heap profile.",
    ),
    doc(
        "redpanda",
        "Why Redpanda",
        "Redpanda speaks the Kafka protocol and runs as a single binary with no ZooKeeper.",
        space="documind",
    ),
]
