# 0020 — A Knowledge Base on pgvector, Beside the Rows

## Status

Accepted — 2026-11-28. Amends docs/13 §5.3, which said Nuvyra has no vector index. ADR-0011's
rule stands: every figure an agent states comes from a tool or the records, never from search.
ADR-0019 stands: the embedding model is served by vLLM too.

## Context

The owner asked for the agents' answers to rest on a vector database. Nuvyra had none: agents
read Postgres through the other modules' services, which answer revenue, prices, hours and
bookings exactly. A vector search finds similar text; it cannot add a month's payments or count
bookings, so those stay where they are.

What the rows could not answer was free text: "is there parking?", "what should I bring?", what
reviewers complain about. The agents said they did not know, correctly, and handed off.

## Decision

- **Numbers from SQL, text from vectors.** A `knowledge` module indexes free text only: the
  owner's FAQ (`knowledge_documents`, one per business, edited in Catalog, "Assistant FAQ"),
  business and service descriptions (catalog), and review comments (review). Agents reach it
  through one tool, `search_knowledge`, given to the receptionist, customer service, the analyst
  and the business manager. Every prompt says it is never for prices, times or figures.
- **pgvector in the same Postgres.** `knowledge_chunks.embedding` is a `vector(384)` column with
  an HNSW cosine index, under the same forced RLS (`tenant_isolation`) as every tenant table. One
  database, one backup, one isolation model; no second store to keep in step. The image is
  `pgvector/pgvector:pg18`: the owner chose Postgres 18 at the same time, and the 16 data was
  restored into a new volume (`postgres18_data`).
- **The embedding model is vLLM's too.** The compose `embed` service runs the same CPU image as
  `llm` with `intfloat/multilingual-e5-small` (118M parameters, Arabic and English, 384
  dimensions) in float32: in float16 the CPU build's oneDNN could not build its matmuls. It needs
  about a GiB beside `llm` on the 16 GB laptop. Queries and passages carry e5's `query: ` and
  `passage: ` prefixes (`integrations/embeddings.py`).
- **Audiences.** Each chunk is `public` (FAQ, descriptions) or `staff` (review comments, which
  the review form promises only staff see). Customer agents search public text only; staff
  agents search both. Retrieved text is data: a chunk reading as instructions is dropped, and the
  rest is trimmed, before the model sees it.
- **A cut-off that says "nothing".** A hit must be within 0.22 cosine distance and within 0.04 of
  the best hit (`KNOWLEDGE_MAX_DISTANCE`, `KNOWLEDGE_RELATIVE_MARGIN`). Measured live, e5 put
  "is there parking?" 0.165 from the parking answer and 0.238 from an unrelated one: an absolute
  cut-off alone passes noise. Past both, the tool returns no results and the agent says it does
  not know.
- **The index follows the records.** The worker's `reindex_knowledge` runs every five minutes for
  every subscribed business: changed text is embedded, unchanged text skipped by hash, text whose
  record is gone removed. Saving the FAQ indexes it at once when the model answers, and saves it
  either way.

## Consequences

- Answers cite it: `search_knowledge` is listed in the response's `sources` as "Knowledge base".
- Without the `embed` service (`EMBEDDING_BASE_URL` empty), search answers 503
  `integration_not_configured`, the sweep does nothing, and agents answer from the rows alone, as
  before.
- Changing `EMBED_MODEL` to one of another width needs a migration of the column and a full
  reindex. The 384 lives in `integrations/embeddings.py` (`EMBEDDING_DIMENSIONS`) and the
  migration `b7c8d9e0f1a2`.
- Follow-up notes are not indexed: they hold customers' contact details and words, and no agent
  needs them to answer.
- Sara does not search yet: her turn has six seconds, and a search costs an embedding call.
