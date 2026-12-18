# 0004. pgvector in Postgres instead of a dedicated vector database

Status: accepted, 2026-12-18

## Decision

Vectors, full-text index and document metadata live in one Postgres 17
database with the pgvector extension. Chunks have an HNSW index
(`vector_cosine_ops`) and a GIN index on a generated `tsvector`. Re-indexing a
document is one transaction (delete + insert), so readers never see half of it.
Per ADR-0001 of the CMS, it's DocuMind's own database, on the shared server
when the projects run together.

| Option | Trade-off |
|---|---|
| **pgvector (chosen)** | One system for vectors, text search, filters and transactions; SQL joins with metadata. Comfortable to millions of vectors. |
| Qdrant / Weaviate / Milvus | Faster at very large scale, richer filtering and quantization; another service to run, back up and keep in sync. |
| Pinecone (hosted) | No ops, but paid beyond the free tier and data leaves your infrastructure. |
| FAISS in memory | Fastest for a static corpus; no persistence, no filters, no transactions. |

HNSW vs IVFFlat: HNSW gives better recall without a training step and handles
inserts well; it costs more memory and slower builds. At this size either works.
