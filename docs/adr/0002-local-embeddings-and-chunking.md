# 0002. Local embeddings and heading-aware chunking

Status: accepted, 2026-12-18

## Embeddings

`BAAI/bge-small-en-v1.5` through fastembed (ONNX Runtime, CPU): 384
dimensions, ~65 MB, ~280 MB RAM, ~0.5 s per 32 passages on the dev laptop.
The model is baked into the image, so containers start offline and every
replica uses identical weights. bge expects an instruction prefix on queries
only (`QueryEmbedder`); documents are embedded as they are.

| Option | Why not (here) |
|---|---|
| Hosted embeddings (Gemini, OpenAI, Voyage) | Better quality, but every re-index spends quota on the free tier, and text leaves the machine. |
| A larger local model (bge-base/large, e5-large) | Better recall, but 3-4x the RAM on a 3.6 GB laptop. Worth trying if the eval shows misses. |
| sentence-transformers + PyTorch | Same models, ~1.5 GB heavier image. |

The model is not interchangeable at runtime: changing it means a migration
(vector size) and a full re-index.

## Chunking

1. Split at headings and keep the path ("Architecture > Data flow > Event lifecycle").
2. Pack whole paragraphs up to 1,200 characters (~300 tokens); split giant ones at sentence ends; keep code blocks whole.
3. Repeat the last paragraph of a chunk at the start of the next (overlap).
4. Embed the heading path together with the text, so a chunk saying "restart it" still carries what "it" is.

| Option | Trade-off |
|---|---|
| Fixed windows (every 500 tokens) | Simple; cuts sentences and mixes topics, which blurs the vector. |
| Heading-aware (chosen) | Chunks follow the author's structure; needs markdown. |
| Semantic chunking (split where meaning shifts) | Can be better; slower and needs the model at ingest time for every sentence. |
| Late chunking / parent-document retrieval | Retrieve small chunks, give the LLM the surrounding section. A good next step. |
