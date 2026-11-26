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
  conversations.py    conversation context window, rolling summary, ownership lookup
  ingestion/
    parsers.py        PDF / DOCX / HTML / Markdown / text → sections with page and heading
    chunking.py       token-aware recursive splitter with metadata
    pipeline.py       parse → chunk → embed → store, with failure handling
    worker.py         Postgres-backed job queue, stale-job recovery, workspace expiry
    shared.py         seeding the shared demo corpus
  retrieval/
    search.py         dense (pgvector), keyword (full-text), reciprocal-rank fusion
    documents.py      whole-document requests: target resolution, passages in reading order
    query.py          conversational rewrite and HyDE
  generation/
    prompts.py        instructions, escaped and labelled sources, output schema
    citations.py      citation and quote validation, grounding decision
    pipeline.py       retrieve_context + answer_question
  guardrails/         uploads, questions, injection, PII, moderation policy, rate limits, origin
  llm/client.py       OpenAI wrapper: Responses API, embeddings, errors, usage and cost
  routes/             health, session, documents, conversations, chat
  frontend.py         SPA serving and security headers
eval/                 dataset, corpus, metrics, judge, runner, results
frontend/src/         React app
```

## Data model

| Table | Purpose |
| --- | --- |
| `guests` | Anonymous workspaces with an expiry |
| `documents` | Owner (NULL = shared corpus), file metadata, `status` (pending → processing → ready / failed), error, counts |
| `document_blobs` | Original upload (kept for reprocessing, never served) and its PII-redacted extracted text |
| `chunks` | Text, page, heading, token count, `vector(1536)` with an HNSW cosine index, generated `tsvector` with a GIN index |
| `conversations` | Per-guest conversation: title, rolling summary and the number of messages it covers, timestamps |
| `messages` | Role, content, status (answer kind), citations and retrieval details as JSON, timestamp |
| `usage_events` | Every billable call: operation, model, tokens and cost. Drives quotas and spend caps. |

Deleting a guest cascades to documents, originals, chunks, conversations and messages. Deleting
a document cascades to its original and chunks.

## Ingestion

1. The upload is validated. If the same content was uploaded before, the existing document is
   returned (and retried in place if it had failed). Otherwise the original is stored with
   `status=pending` and the worker is woken.
2. The worker claims a job with `UPDATE … WHERE id = (SELECT … FOR UPDATE SKIP LOCKED)`. Jobs
   stuck in `processing` for more than ten minutes (for example after a restart) are reclaimed.
3. Parsing runs in a thread. PDF pages keep their numbers; DOCX, HTML and Markdown keep their
   headings.
4. **High-risk PII is redacted** from each section before anything else uses the text.
5. The text is chunked: short sections on the same page are merged and duplicate chunks are
   dropped.
6. Every chunk is **moderated**. Unsafe passages are stored with `withheld=true` and are never
   retrieved.
7. Each chunk is embedded with its document title and heading as a prefix (contextual headers).
8. Chunks are replaced atomically, the redacted extracted text is stored next to the original,
   and the document becomes `ready`.
9. Failures carry a user-facing reason. Transient model or moderation errors are retried up to
   three attempts. The original is kept, so `POST /api/documents/{id}/reprocess` can rerun
   ingestion later.

## Retrieval and generation

`answer_question` (in `generation/pipeline.py`):

1. Redacts high-risk PII from the question and refuses prompt-exfiltration requests.
2. Moderates the question and assesses it as **block**, **self-harm support**, **sensitive**
   (educational-only mode) or **allow**. If moderation is unavailable, it fails closed.
3. Runs `retrieve_context`:
   - **Rewrite:** rewrites the question into a standalone query from the conversation context
     (the last 6 messages plus a rolling summary).
   - **Whole-document requests** ("summarise the uploaded document", "main points"): resolves
     the target document from its name, the previous answer's citations, or the latest upload,
     and reads its passages in order.
   - **Otherwise:** optional HyDE, then embedding and a dense HNSW search with pgvector
     iterative scans (hybrid RRF is configurable). A small extra search over the documents cited
     in the previous answer keeps follow-ups on topic.
   - **Scope:** everything is restricted to ready, non-withheld passages that the guest can read.
4. Drops the passages if the best similarity is below `MIN_RELEVANCE` (0.35).
5. Calls the Responses API with a JSON schema: `kind`, `answer` and `citations`. The four kinds
   are documents, general_knowledge, clarification and insufficient_evidence.
6. Runs a canary check, then moderates the answer.
7. Applies kind-specific handling:
   - documents: citation and quote validation, and an ungrounded answer becomes insufficient
     evidence;
   - general knowledge and clarification: citations are stripped;
   - every answer: PII redaction.

`POST /api/chat/stream` runs the same flow with an event callback. It emits `status` events
(searching, writing, checking) and `delta` events with checked answer segments, then a
`final` event with the saved, validated answer, or an `error` event. See the streaming
section in [security.md](security.md).

`routes/chat.py` loads the conversation (ownership-checked), refreshes the rolling summary once
four or more messages have left the recent window, and calls the pipeline. It saves the user and
assistant messages only after the answer succeeds. Usage is recorded either way.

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
