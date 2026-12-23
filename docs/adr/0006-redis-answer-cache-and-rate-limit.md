# 0006. Redis answer cache with generation keys, fixed-window rate limit, fail open

Status: accepted, 2026-12-23

## Context

`/ask` is the only endpoint that spends LLM quota, and the free tier is small.
People ask the same questions repeatedly, and one client in a loop could use
up the day's quota for everyone.

## Decision

- **Answer cache.** Key = SHA-256 of (index generation, model, normalized
  question, space, number of sources). Value = the answer with its
  citations, as JSON, with a 24 h TTL. Only answers the LLM produced are
  cached: a refusal from the relevance gate costs nothing to recompute.
- **Invalidation by generation, not deletion.** A counter in Redis is part of
  every key. A sync that adds, changes or removes a document increments it,
  so every old answer becomes unreachable at once, with no `SCAN`/`DEL`. The
  orphaned entries expire through their TTL, and `allkeys-lru` evicts them
  first if memory is tight. The model name is in the key too, so switching
  models never serves the old model's answers.
- **Rate limit.** Fixed window per client address: `INCR` plus `EXPIRE NX` in
  one transaction; above the limit → `429` with `Retry-After`. `INCR` is
  atomic, so the count is right across several API replicas, which is the
  reason to keep it in Redis and not in process memory.
- **Fail open.** Short socket timeouts (0.5 s). Any Redis error is logged and
  treated as a miss or as "allowed". Redis is an optimisation; an outage
  must not take `/ask` down with it.
- **No persistence** (`--save "" --appendonly no`), 48 MB cap with LRU
  eviction: everything in it can be recomputed.

## Options considered

| Option | Trade-off |
|---|---|
| Cache in process memory (`functools.lru_cache`) | No extra service; lost on restart, not shared between replicas, and can't do a shared rate limit. |
| Semantic cache (match similar questions by embedding) | Catches paraphrases; a wrong match returns the answer to a *different* question. Needs its own eval first. |
| Delete keys on sync (`SCAN` + `DEL`) | Frees memory immediately; slow on a big keyspace and racy with concurrent writes. |
| Sliding-window log (sorted set) | Exact limit; more memory and work per request. |
| Token bucket | Allows bursts with a steady average; needs a Lua script to be atomic. Better for a public API. |
| Fail closed (refuse when Redis is down) | Protects quota strictly; turns a cache outage into an `/ask` outage. |

## Consequences

- A paraphrased question is a miss. The `cached` flag and the log line
  (`cached=True/False`) show the hit rate, which decides whether a
  semantic cache is worth building.
- Fixed windows can let up to 2x the limit through across a window boundary.
- Behind a reverse proxy, the client address must come from the forwarded
  header (`uvicorn --proxy-headers`), or all users share one limit.
