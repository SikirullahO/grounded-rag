# Architecture

A modular monolith: one FastAPI process serves the API and the built React app, and runs the
ingestion worker. PostgreSQL with pgvector holds all state. The OpenAI API provides embeddings and
generation.

## Modules

```
backend/app/
  main.py             app factory: middleware, routers, worker lifecycle, static frontend
  config.py           all settings (environment variables)
  access.py           the single document-authorization rule
  auth.py             guest sessions (signed cookie)
  usage.py            usage events, per-guest quotas, global spend caps
  ingestion/
    parsers.py        PDF / DOCX / HTML / Markdown / text → sections with page and heading
    chunking.py       token-aware recursive splitter with metadata
    pipeline.py       parse → chunk → embed → store, with failure handling
    worker.py         Postgres-backed job queue, stale-job recovery, workspace expiry
    shared.py         seeding the shared demo corpus
  retrieval/
    search.py         dense (pgvector), keyword (full-text), reciprocal-rank fusion
    query.py          conversational rewrite and HyDE
  generation/
    prompts.py        instructions, escaped and labelled sources, output schema
    citations.py      citation and quote validation, grounding decision
    pipeline.py       retrieve_context + answer_question
  guardrails/         uploads, questions, injection heuristics, rate limits, origin, request size
  llm/client.py       OpenAI wrapper: Responses API, embeddings, errors, usage and cost
  routes/             health, session, documents, chat
  frontend.py         SPA serving and security headers
eval/                 dataset, corpus, metrics, judge, runner, results
frontend/src/         React app
```

## Data model

| Table | Purpose |
| --- | --- |
| `guests` | Anonymous workspaces with an expiry |
| `documents` | Owner (NULL = shared corpus), file metadata, `status` (pending → processing → ready / failed), error, counts |
| `document_blobs` | Raw upload bytes, deleted after ingestion |
| `chunks` | Text, page, heading, token count, `vector(1536)` with an HNSW cosine index, generated `tsvector` with a GIN index |
| `usage_events` | Every billable call: operation, model, tokens and cost. Drives quotas and spend caps. |

Deleting a guest cascades to documents, blobs and chunks.

## Ingestion

1. The upload is validated and stored with `status=pending`. The worker is woken.
2. The worker claims a job with `UPDATE … WHERE id = (SELECT … FOR UPDATE SKIP LOCKED)`. Jobs stuck
   in `processing` for more than ten minutes (for example after a restart) are reclaimed.
3. Parsing and chunking run in a thread. PDF pages keep their numbers; DOCX, HTML and Markdown
   keep headings. Short sections on the same page are merged; duplicate chunks are dropped.
4. Each chunk is embedded with its document title and heading prefixed (contextual headers).
5. Chunks are stored, the raw blob is deleted and the document becomes `ready`.
6. Failures carry a user-facing reason. Transient model errors are retried up to three attempts.

## Retrieval and generation

`retrieve_context`:

- Rewrites the question (for follow-ups only) and optionally appends a HyDE passage.
- Embeds the query, then runs a dense HNSW search (with pgvector iterative scans, so the owner
  filter does not reduce recall) and a full-text search over the OR of the query's lexemes.
- Both searches are restricted to ready documents the guest can read, then fused with RRF
  (k = 60).

`answer_question`:

- Gates on the best cosine similarity: below `MIN_RELEVANCE`, it returns insufficient evidence.
- Builds the prompt and calls the Responses API with a JSON schema: status, answer and citations
  with quotes.
- Validates the output, then returns the answer, citations, warnings, latency and cost.

## Deployment shape

A single Docker image. A Node build stage produces the SPA; the Python stage installs the backend,
pre-caches the tokenizer and runs `alembic upgrade head` before `uvicorn`. One web service on
Render and one Neon Postgres database. See [deployment.md](deployment.md).

## Scaling beyond the demo

These changes are deliberately not made yet:

- Move the rate limiter to Postgres or Redis and the worker to its own process once there is more
  than one instance.
- Add a reranker or per-user caching if evaluation and traffic justify them.
- Add OCR and table-aware parsing for richer documents.
