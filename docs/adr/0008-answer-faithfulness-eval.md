# 0008. Answer-faithfulness eval: deterministic checks, traps, no LLM judge

Status: accepted, 2026-12-30

## Context

The retrieval eval (ADR 0003) proves the right passages are found. It says
nothing about what the model then writes: does it stay inside the sources,
cite them, and refuse when they don't answer the question?

## Decision

`python -m evals.run_answers` asks the questions through the real `/ask`
path (hybrid search, relevance gate, Gemini, citation parsing) and grades
each answer with deterministic checks:

| Check | Catches |
|---|---|
| answered, right source | refusing what the docs cover; citing the wrong document |
| fully cited (every 4+ word sentence has [n]) | claims with no source |
| no invented citations | [7] when 5 sources were given |
| grounded: every number appears in a source it cites | made-up figures, even in a cited sentence |
| refused (off-topic and traps) | answering from outside knowledge |

**Traps** are new: in-domain questions the docs don't answer, worded to
pull in near-misses (Redis and PostgreSQL appear only as rejected
alternatives, Kubernetes only as future work). They are where RAG systems
usually invent answers.

**No LLM judge.** A judge has its own biases (it prefers long and
confident answers), costs quota, and needs its own eval. Every check above
is exact and explainable; a judge would only be worth it for paraphrased
claims ("is this sentence supported?"), which the number check covers in
part.

## Results (2026-12-30, gemini-3-flash-preview)

| Check | Result |
|---|---|
| answerable: answered, right source, fully cited, no invented, grounded | 10/10 each |
| off-topic refused | 5/5 (4 by the relevance gate, no LLM call; 1 by the model) |
| traps refused | 5/5 (**all 5 passed the gate**: the model refused) |

16 LLM calls, 21k tokens; 2 questions got no answer (per-minute quota), not
scored. The other 10 answerable questions run next (`--start 10`).

## What it showed

- **The relevance gate does not stop in-domain traps.** All five reached the
  model, because retrieval did find related text. The prompt's "reply
  exactly: I don't know" and the model did the refusing. The gate's 0.80
  rejection (ADR 0003) is for off-topic questions only; for traps, the
  prompt is the only defence, so it needs this eval to keep it honest.
- **Free tier:** 20 requests per model per day and a per-minute limit (a 5 s
  pause hit it; 12 s is the default). Some listed models (gemini-2.5-flash)
  return 404 for new keys. The adapter now retries a transient failure once
  (a caller is waiting), reads Google's delay from the body
  (`RetryInfo.retryDelay`) and passes it to the client as `Retry-After`.

## Limits

10+5+5 questions is a first reading, not a rate. Numbers written as words
aren't checked; a sentence can be cited and still misstate its source in
words.
