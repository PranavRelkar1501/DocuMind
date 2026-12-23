# 0007. OpenTelemetry tracing, configured by standard variables, Jaeger for development

Status: accepted, 2026-12-23

## Context

`/ask` is a chain: cache lookup, query embedding, vector search, keyword
search, fusion, the LLM call. When it is slow or wrong, a log line with a
total latency doesn't say which step to blame. Metrics give rates and
averages; a trace shows one request, step by step.

## Decision

- **Instrument with the OpenTelemetry API, always.** Services call
  `tracer.start_as_current_span(...)` for each step. Without a configured
  SDK the API is a no-op, so the code needs no feature flag.
- **Configure with the standard `OTEL_*` variables.** Setting
  `OTEL_EXPORTER_OTLP_ENDPOINT` turns export on (OTLP over HTTP); unset means
  off. Any OTLP backend works (Jaeger, Grafana Tempo, Honeycomb, Datadog)
  with no code change.
- **Spans:** `ask` → `cache.lookup` / `retrieve` (→ `embed_query`,
  `vector_search`, `keyword_search`) → `chat <model>` → `cache.store`, plus
  `sync`. FastAPI and httpx are auto-instrumented, so the HTTP request is
  the root span and calls to Gemini and the CMS are child spans.
- **Attributes that answer real questions:** hits and top similarity
  (was retrieval the problem?), cache hit, answered, and token counts under
  the OpenTelemetry **GenAI** names (`gen_ai.request.model`,
  `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`).
- **No user text in traces.** Questions and answers are never span
  attributes, and a request hook cuts the query string off the HTTP span's
  URL (`/search?q=...` would otherwise record what users typed). A test
  fails if it comes back. Traces are often kept longer, and seen by more
  people, than the data they describe.
- **Never slow a request:** spans are exported in batches from a background
  thread. A dead collector loses traces, not requests. Health checks are
  not traced, and the ASGI-internal send/receive spans are dropped.
- **Logs link to traces:** the `/ask` log line carries `trace=<id>`.
- **Jaeger v2** as a Compose profile for development: one container,
  in-memory storage, UI on :16686.

## What the first traces showed

A cold first search took ~980 ms with `vector_search` at ~520 ms; warm
searches take ~65 ms with `vector_search` at ~15 ms. The cold cost is the
first database connection and model warm-up, which a startup warm-up query
would remove.

## Options considered

| Option | Trade-off |
|---|---|
| Timing logs only | No new dependency; can't show nesting, and correlating steps by hand doesn't scale past one service. |
| Vendor SDK (Datadog, Honeycomb, LangSmith) | Richer UI, LLM-specific views; locks the code to one vendor and usually costs money. |
| Grafana Tempo + Grafana | Same OTLP input; links traces with metrics and logs. Two containers and more RAM; the next step when Grafana arrives. |
| Sample a fraction of traces | Needed at high traffic; at this volume every trace is affordable and more useful. |
