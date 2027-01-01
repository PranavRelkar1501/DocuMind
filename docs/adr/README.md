# Architecture Decision Records

| # | Decision |
|---|---|
| [0001](0001-ports-and-adapters.md) | Ports and adapters: model, embedder, source and store are swappable |
| [0002](0002-local-embeddings-and-chunking.md) | Local embeddings (bge-small) and heading-aware chunking |
| [0003](0003-hybrid-search-and-relevance-gate.md) | Hybrid search, rank fusion, and one relevance gate tuned by evals |
| [0004](0004-pgvector-in-postgres.md) | pgvector in Postgres instead of a dedicated vector database |
| [0005](0005-gemini-free-tier-and-grounded-answers.md) | Gemini free tier, grounded prompt, citations, refusing early |
| [0006](0006-redis-answer-cache-and-rate-limit.md) | Redis answer cache with generation keys, fixed-window rate limit, fail open |
| [0007](0007-opentelemetry-tracing.md) | OpenTelemetry tracing via standard `OTEL_*` variables; Jaeger for development |
| [0008](0008-answer-faithfulness-eval.md) | Answer-faithfulness eval: deterministic checks, in-domain traps, no LLM judge |
| [0009](0009-aws-with-terraform.md) | AWS with Terraform: Fargate, RDS, no NAT, write-only secrets, tested offline |
