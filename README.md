# DocuMind

Ask questions about your project docs and get answers that cite the exact
sections they came from. DocuMind indexes the published content of the
[OpsCMS](https://github.com/PranavRelkar1501/OpsCMS), finds the relevant
passages with hybrid search, and has an LLM answer **only** from them, or
say it doesn't know.

```
                    sync (admin)                       ask
OpsCMS ───published──▶ chunk ─▶ embed ─▶ Postgres ◀── vector search ─┐
 (REST)                (headings) (bge-small, │      + keyword search ├─▶ rank fusion ─▶ relevance gate ─▶ Gemini ─▶ answer + [1][2] citations
                                   local CPU) │                        │        (RRF)       (sim ≥ 0.55)    (free tier)
                                              └─ pgvector HNSW + full-text GIN ─┘                 │
                                                                                     nothing relevant → "I don't know" (no LLM call)
```

## Retrieval quality (measured, not guessed)

`python -m evals.run_retrieval` indexes the AegisScale docs (14 documents,
115 chunks) and asks 22 paraphrased questions plus 5 off-topic ones:

| hit@1 | recall@5 | MRR | off-topic rejected |
|---|---|---|---|
| 0.86-0.91 | 1.00 | 0.91-0.94 | 0.80 |

hit@1 and MRR vary between runs (one question flips between rank 1 and 2:
HNSW search is approximate), which is why CI gates only the stable two: it
re-runs the eval on every pull request and fails below recall@5 0.90 or
rejection 0.80. How the threshold was picked, and the bug this eval caught:
[ADR-0003](docs/adr/0003-hybrid-search-and-relevance-gate.md).

## Answer quality (live, Gemini)

`python -m evals.run_answers` asks through the real `/ask` path and grades
every answer with exact checks, no LLM judge
([ADR-0008](docs/adr/0008-answer-faithfulness-eval.md)): answered, cites the
right document, every sentence cited, no invented citations, every number
found in a cited source; and refuses off-topic questions and **traps**
(in-domain questions the docs don't answer, worded to pull in near-misses).

| answered + right source + fully cited + grounded | off-topic refused | traps refused |
|---|---|---|
| 10/10 | 5/5 | 5/5 |

The traps all passed the relevance gate: the model's refusal is the only
defence there, which is why this eval exists. First reading on
gemini-3-flash-preview; the free tier's 20 requests a day spread it over days.

## Run it

Needs Docker with Compose, and the CMS running first (they share the
`ops-platform` network).

```bash
(cd ../OpsCMS && docker compose up -d --wait)
cp .env.example .env          # set the secrets; optionally your free Gemini key
docker compose up -d --build --wait
curl -X POST localhost:8002/api/v1/sync -H "X-Admin-Key: <DOCUMIND_ADMIN_KEY>"
curl "localhost:8002/api/v1/search?q=why+redpanda"
curl -X POST localhost:8002/api/v1/ask -H 'content-type: application/json' \
     -d '{"question": "Why does AegisScale use Redpanda instead of Kafka?"}'
```

To load your own docs into the CMS: `scripts/seed_cms.py --space <name> files...`.

Get a free Gemini key at https://aistudio.google.com → Get API key, and set
`DOCUMIND_GEMINI_API_KEY` in `.env`. Free-tier quotas are small and change, so
search and sync never use it; only `/ask` does.

**Redis** (started by Compose) caches answers and rate-limits `/ask`
(default 10 per minute per client, `429` with `Retry-After` above that).
Asking the same question again returns `"cached": true` with no LLM call;
any sync that changes the index invalidates every cached answer at once.
If Redis is down, `/ask` keeps working without cache or limit
([ADR-0006](docs/adr/0006-redis-answer-cache-and-rate-limit.md)).

**Tracing** (OpenTelemetry): every `/ask` is one trace, with each step
timed (cache lookup, embedding, vector search, keyword search, the LLM
call) and tagged with hits, similarity, cache hit and token counts. Set
`OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4318` in `.env`, then
`docker compose --profile observability up -d` and open
http://127.0.0.1:16686. Any OTLP backend works
([ADR-0007](docs/adr/0007-opentelemetry-tracing.md)).

## API

| Method | Path | |
|---|---|---|
| POST | `/api/v1/ask` | `{question, space?, sources?}` → answer, `answered`, `cached`, citations, tokens, latency; `429` when rate-limited |
| GET | `/api/v1/search?q=&space=&limit=` | retrieval only: free, shows what `/ask` would use |
| POST | `/api/v1/sync` | `X-Admin-Key` required; re-indexes only changed documents |
| GET | `/healthz`, `/readyz` | liveness, readiness |

## Design

Ports and adapters ([ADR-0001](docs/adr/0001-ports-and-adapters.md)): the
LLM, embedder, document source and store are interfaces, so tests run with
fakes (no key, no model, no quota) and switching Gemini for Claude is one
adapter. All decisions with their alternatives: [docs/adr](docs/adr/README.md).

## Develop

```bash
python3.12 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements-dev.txt
docker compose up -d --wait db redis && docker compose exec db createdb -U documind documind_test
docker run -d -p 127.0.0.1:56379:6379 redis:7-alpine   # or point DOCUMIND_TEST_REDIS_URL at one
.venv/bin/pytest                                  # 39 tests, real pgvector and Redis, fake models
PYTHONPATH=src:. .venv/bin/python -m evals.run_retrieval --sweep
```

## Limitations

Small eval set (may overfit the threshold), no reranker, exact-match caching only
(a paraphrase is a cache miss), no streaming,
answer eval is a first reading (20 questions; numbers in words aren't checked), English only.
