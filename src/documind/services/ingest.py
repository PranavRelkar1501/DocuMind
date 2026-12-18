"""Keep the index in step with the source: add new documents, re-index changed
ones, drop ones that were unpublished. Unchanged documents cost nothing:
a content hash decides, so a re-sync doesn't re-embed the whole corpus."""

import hashlib
from dataclasses import dataclass

from documind.domain.chunking import chunk_markdown
from documind.domain.models import SourceDocument
from documind.ports import ChunkStore, DocumentSource, Embedder

EMBED_BATCH = 32


@dataclass
class SyncReport:
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0
    chunks: int = 0


def content_hash(document: SourceDocument) -> str:
    return hashlib.sha256(f"{document.title}\x00{document.body}".encode()).hexdigest()


async def sync(
    source: DocumentSource, store: ChunkStore, embedder: Embedder, max_chars: int = 1200
) -> SyncReport:
    report = SyncReport()
    stored = await store.stored_hashes()
    seen: set[tuple[str, str]] = set()

    async for document in source.published():
        key = (document.space, document.slug)
        seen.add(key)
        digest = content_hash(document)
        if stored.get(key) == digest:
            report.unchanged += 1
            continue
        chunks = chunk_markdown(document.title, document.body, max_chars)
        embeddings: list[list[float]] = []
        for start in range(0, len(chunks), EMBED_BATCH):
            batch = chunks[start : start + EMBED_BATCH]
            embeddings += await embedder.embed([c.embedding_text() for c in batch])
        await store.replace_document(document, digest, chunks, embeddings)
        report.chunks += len(chunks)
        if key in stored:
            report.updated += 1
        else:
            report.added += 1

    gone = [key for key in stored if key not in seen]
    await store.delete_documents(gone)
    report.removed = len(gone)
    return report
