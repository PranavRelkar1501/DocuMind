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

| answered (right source, fully cited) | invented numbers or citations | off-topic refused | traps refused |
|---|---|---|---|
| 21/22 | 0 | 10/10 | 10/10 |

All 22 answerable questions over two runs on gemini-3-flash-preview (the
free tier's 20 requests a day spread it over days). The one miss was a
false refusal: retrieval returned the right document but not the section
with the answer, so the model correctly said it didn't know. The traps all
passed the relevance gate: the model's refusal is the only defence there,
which is why this eval exists.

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

## Deploy to AWS (Terraform)

`infra/aws/` puts DocuMind on **ECS Fargate** behind a load balancer, with
**RDS PostgreSQL** (pgvector) in private subnets and secrets in SSM
([ADR-0009](docs/adr/0009-aws-with-terraform.md)). Designed to deploy for a
demo and destroy the same day.

**Tested without an AWS account**: `terraform test` runs against a mocked
AWS provider (no credentials, no cost) and checks what must stay true: the
database is private, encrypted and reachable only from the app; the task can
read exactly its three secrets and nothing else; secrets reach the container
only by reference; the load balancer admits only `allowed_cidrs`, and
`0.0.0.0/0` is refused unless asked for. Each test was shown to fail when
its property was broken. TFLint and Trivy run clean; every accepted Trivy
finding is explained where it is ignored.

```bash
cd infra/aws
terraform init -backend=false && terraform test   # 11 tests, offline
tflint --init && tflint --recursive
trivy config .
```

**No secret is stored in the Terraform state**: passwords are *ephemeral*
random values written through *write-only* arguments (`password_wo`,
`value_wo`); the Gemini key is written to SSM by you, never by Terraform.

Deploying needs an AWS account. It is done **from GitHub, with no AWS keys
stored anywhere**: the workflow gets 1-hour credentials through OIDC, and the
role trusts only this repository's `aws-demo` environment.

```bash
# once, with admin rights, from your laptop: state bucket, OIDC provider, deploy role
cd infra/aws/bootstrap
terraform init && terraform apply -var github_repository=<owner>/DocuMind
terraform output    # copy into Settings > Environments > aws-demo > variables

# once: the Gemini key goes to SSM, never through Terraform or GitHub
read -rs KEY && aws ssm put-parameter --type SecureString \
  --name /documind/demo/gemini_api_key --value "$KEY"
```

In the `aws-demo` environment also set `ALLOWED_CIDRS` (e.g.
`["203.0.113.7/32"]`) and the secret `BUDGET_EMAIL`. Then run **Actions >
Deploy to AWS** with `plan`, then `apply` (builds and pushes the image
tagged with the commit, applies the reviewed plan, runs migrations as a
one-off task and fails if they fail, waits for `/healthz`), and `destroy`
the same day. The bootstrap is tested offline too: only this repo's
environment can assume the role, and the role can't create users or keys,
edit its own permissions, or act outside its region.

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
