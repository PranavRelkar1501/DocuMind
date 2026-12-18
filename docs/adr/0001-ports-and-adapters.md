# 0001. Ports and adapters

Status: accepted, 2026-12-18

## Context

Four things here are likely to change: the LLM (Gemini free tier today, maybe
Claude later), the embedding model, the document source (the CMS, files) and
the store. The CMS chose a plain layered design because its database *is* the
product; DocuMind's value is in the pipeline between those parts.

## Decision

`ports.py` declares four Protocols: `Embedder`, `LLM`, `DocumentSource`,
`ChunkStore`. Services (`services/ingest.py`, `services/ask.py`) depend only on
them. Adapters implement them (`adapters/`), and `container.py` is the single
place that picks real ones. Tests swap in fakes (`tests/fakes.py`): a
hash-based embedder, a scripted LLM, an in-memory source.

## Consequences

- Moving from Gemini to Claude is one new adapter with a `generate()` method.
- `FileSource` (the eval corpus) and `CmsSource` are two adapters of the same
  port, which is how the eval runs in CI without the CMS.
- The whole test suite runs with no API key, no model download and no quota.
- Cost: more files and one level of indirection than a script would need.
