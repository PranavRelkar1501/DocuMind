# 0003. Hybrid search, rank fusion, and one relevance gate tuned by evals

Status: accepted, 2026-12-18

## Decision

- Each question runs two searches (20 candidates each): **vector** (cosine
  distance on pgvector, finds meaning) and **keyword** (Postgres full-text,
  finds exact terms such as names and error codes).
- Results are merged with **Reciprocal Rank Fusion**: score = Σ 1/(60 + rank).
  Ranks, not raw scores, because cosine similarity and `ts_rank` are on
  unrelated scales. A chunk found by both rises to the top.
- **One relevance gate**: every hit, however it was found, needs cosine
  similarity ≥ 0.55 to the question. With no hit left, `/ask` refuses
  without calling the LLM.

## How 0.55 was chosen

`python -m evals.run_retrieval --sweep` over 22 answerable and 5 unanswerable
questions (paraphrased, not copied from headings):

| min_similarity | hit@1 | recall@5 | MRR | off-topic rejected |
|---|---|---|---|---|
| 0.50 | 0.91 | 1.00 | 0.94 | 0.60 |
| **0.55** | **0.91** | **1.00** | **0.94** | **0.80** |
| 0.60 | 0.82 | 0.91 | 0.84 | 1.00 |
| 0.70 | 0.55 | 0.55 | 0.55 | 1.00 |

0.55 favours answering: a leaked off-topic question still meets a prompt
that tells the model to say "I don't know", while a wrongly refused real
question has no second chance. CI fails if recall@5 drops below 0.90 or
rejection below 0.80.

## A bug the eval caught

The first version treated any keyword match as relevant. With OR-ed terms,
"Give me a recipe for chocolate cake" matched a document on the word "give":
rejection was 0.20. Keyword hits now carry their similarity too and face the
same gate (regression test: `test_a_keyword_match_alone_does_not_pass_the_relevance_gate`).

## Limits, honestly

Five negatives is a small set: the threshold may be overfit to it. The
corpus is one project's docs. Next: more questions, a cross-encoder reranker
(if RAM allows), and answer-level evals with the LLM.
