"""ChunkStore on PostgreSQL + pgvector: one database for vectors, text search
and metadata, so a hybrid query never has to join across two systems."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import Text, delete, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from documind.adapters.tables import ChunkRow, DocumentRow
from documind.domain.models import Chunk, Hit, SourceDocument

_HIT_COLUMNS = (
    ChunkRow.id,
    DocumentRow.space,
    DocumentRow.slug,
    DocumentRow.title,
    DocumentRow.url,
    ChunkRow.heading,
    ChunkRow.text,
)


def _hit(row: Any, score: float, similarity: float | None = None) -> Hit:
    return Hit(
        chunk_id=str(row.id),
        space=row.space,
        slug=row.slug,
        title=row.title,
        url=row.url,
        heading=row.heading,
        text=row.text,
        score=score,
        similarity=similarity,
    )


class PostgresChunkStore:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessionmaker

    async def stored_hashes(self) -> dict[tuple[str, str], str]:
        async with self._sessions() as session:
            rows = await session.execute(
                select(DocumentRow.space, DocumentRow.slug, DocumentRow.content_hash)
            )
            return {(r.space, r.slug): r.content_hash for r in rows}

    async def replace_document(
        self,
        document: SourceDocument,
        content_hash: str,
        chunks: Sequence[Chunk],
        embeddings: Sequence[Sequence[float]],
    ) -> None:
        # One transaction: a reader sees the old chunks or the new ones, never a mix.
        async with self._sessions() as session, session.begin():
            await session.execute(
                delete(DocumentRow).where(
                    DocumentRow.space == document.space, DocumentRow.slug == document.slug
                )
            )
            row = DocumentRow(
                space=document.space,
                slug=document.slug,
                title=document.title,
                url=document.url,
                version=document.version,
                content_hash=content_hash,
            )
            session.add(row)
            await session.flush()
            session.add_all(
                ChunkRow(
                    document_id=row.id,
                    ordinal=chunk.ordinal,
                    heading=chunk.heading,
                    text=chunk.text,
                    embedding=list(embedding),
                )
                for chunk, embedding in zip(chunks, embeddings, strict=True)
            )

    async def delete_documents(self, keys: Sequence[tuple[str, str]]) -> None:
        if not keys:
            return
        async with self._sessions() as session, session.begin():
            await session.execute(
                delete(DocumentRow).where(tuple_(DocumentRow.space, DocumentRow.slug).in_(keys))
            )

    async def vector_search(
        self, embedding: Sequence[float], limit: int, space: str | None
    ) -> list[Hit]:
        distance = ChunkRow.embedding.cosine_distance(list(embedding))
        query = (
            select(*_HIT_COLUMNS, distance.label("distance"))
            .join(DocumentRow)
            .order_by(distance)
            .limit(limit)
        )
        if space:
            query = query.where(DocumentRow.space == space)
        async with self._sessions() as session:
            rows = await session.execute(query)
            # cosine similarity = 1 - cosine distance
            return [_hit(r, 1 - r.distance, 1 - r.distance) for r in rows]

    async def keyword_search(
        self, query: str, embedding: Sequence[float], limit: int, space: str | None
    ) -> list[Hit]:
        # websearch_to_tsquery treats user text safely ("quoted phrases", -exclusions)
        # and never raises a syntax error. OR-ing the terms (instead of the
        # default AND) lets a question match chunks that share only some words.
        terms = func.replace(func.websearch_to_tsquery("english", query).cast(Text), " & ", " | ")
        tsquery = func.to_tsquery("english", terms)
        rank = func.ts_rank_cd(ChunkRow.search, tsquery)
        # Also measure meaning, so keyword matches face the same relevance gate:
        # sharing one common word ("give", "explain") doesn't make a chunk relevant.
        distance = ChunkRow.embedding.cosine_distance(list(embedding))
        statement = (
            select(*_HIT_COLUMNS, rank.label("rank"), distance.label("distance"))
            .join(DocumentRow)
            .where(ChunkRow.search.op("@@")(tsquery))
            .order_by(rank.desc())
            .limit(limit)
        )
        if space:
            statement = statement.where(DocumentRow.space == space)
        async with self._sessions() as session:
            rows = await session.execute(statement)
            return [_hit(r, float(r.rank), 1 - r.distance) for r in rows]
