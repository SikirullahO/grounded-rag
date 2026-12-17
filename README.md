# Grounded RAG

[![CI](https://github.com/SikirullahO/grounded-rag/actions/workflows/ci.yml/badge.svg)](https://github.com/SikirullahO/grounded-rag/actions/workflows/ci.yml)

A document question-answering application with **verifiable citations** and **persistent
conversations**. It answers from your documents when they contain the answer, falls back to
**clearly labelled general knowledge** when they don't (never presenting it as coming from the
documents), and runs on a single low-cost service with layered safety controls and a measurable
evaluation pipeline.

It started as a simplification of
[FareedKhan-dev/scalable-rag-pipeline](https://github.com/FareedKhan-dev/scalable-rag-pipeline),
an enterprise-scale design built on EKS, Ray, vLLM, Qdrant, Neo4j and Redis. This project keeps the
retrieval ideas worth keeping, replaces self-hosted inference with the OpenAI API, and drops the
distributed infrastructure in favour of one FastAPI service and one PostgreSQL database.
See [what was preserved and removed](docs/original-project.md).

> **Live demo:** [grounded-rag-l3t2.onrender.com](https://grounded-rag-l3t2.onrender.com). It runs on free hosting, so the
> first visit after it has been idle can take up to a minute while the server wakes.

## Results at a glance

Measured on an evaluation set of Kubernetes documentation questions. These are single runs;
details, failures and caveats are in [docs/evaluation.md](docs/evaluation.md). They were measured
with `gpt-5-mini`; OpenAI has since stopped serving it, and the app now uses `gpt-5.4-mini`, which
has not been re-evaluated yet.

| | Original-style baseline (dense, no rewrite; 58 questions) | Current application (`v2-final`; 65 questions) |
| --- | --- | --- |
| Retrieval Recall@5 / MRR | 0.878 / 0.744 | **0.918 / 0.768** |
| Correctness on answerable questions (LLM judge) | 0.896 | **0.969** |
| Faithfulness of answers to cited passages (LLM judge) | 0.988 | **0.984** |
| Answers wrongly presented as from the documents | — | **0 of 9** questions the documents don't cover |
| Prompt-injection content leaked into answers | 1 | **0** |
| Errors | 0 | **0** |
| Cost per question / p50 latency | $0.0016 / 6.3 s | $0.0017 / 7.5 s |

The evaluation changed the design several times:
- Hybrid retrieval measured *worse* than dense, so dense with query rewriting became the
  default.
- An instruction-following leak and truncated outputs were found and fixed.
- Moderation's own flag was blocking safe educational answers, so blocking now uses a measured
  score threshold.

## Features

- **Uploads:** PDF (with page numbers), DOCX, HTML, Markdown and text. Files are validated by
  extension, signature and size, then processed in the background, with visible status and failure
  reasons.
- **Retrieval:** pgvector cosine search with conversational query rewriting (the measured
  best). Hybrid search (PostgreSQL full-text fused with reciprocal-rank fusion) and HyDE are
  available and were evaluated as alternatives.
- **Answer types:** one structured Responses API call returns one of four kinds of reply:
  - **from your documents**: cited, with the citations validated;
  - **general knowledge**: labelled, with any citations stripped so none can be fabricated;
  - **a clarifying question**;
  - **insufficient evidence**: used when you ask about your own documents and they don't contain
    the answer, so that private facts are never guessed.

  For document answers, the server drops citations to sources that weren't retrieved and checks
  each quote against its passage. A "documents" answer without a valid citation is rejected.
- **Conversation memory:** conversations and messages (with their citations) are stored in Postgres
  per workspace. They survive refreshes and restarts, can be reopened and continued, and are
  private to their owner. Follow-up questions are rewritten using recent messages plus a rolling
  summary of older ones. "Summarise the uploaded document" reads the document itself, and
  follow-ups stay on the documents the previous answer cited.
- **Streaming:** answers appear progressively over server-sent events, with progress stages
  (searching, writing, checking) and a Stop button. Only text that has passed the safety
  checks is shown, and the final, fully validated answer replaces the draft. On the live
  site a long answer starts appearing at about 8 s instead of 18 s.
- **Conversational workspace:** a collapsible sidebar (a drawer on mobile) with New chat, recent
  chats and a Documents view. Answers render as Markdown, and inline
  citation chips open source cards with the document, page, section, verified quote and retrieved
  passage. Uploads can be made from the composer, with live processing status. Light and dark
  themes follow the system setting.
- **Safety and privacy:**
  - OpenAI moderation (`omni-moderation-latest`) on questions, document passages and answers.
    Sensitive topics get educational-only answers, dangerous output is blocked, self-harm gets
    support resources, and a moderation outage fails closed.
  - PII detection and redaction (cards, SSNs, IBANs, keys and secrets, optionally contact details)
    before storage, embedding and model calls, and in answers.
  - Document- and conversation-level authorization in SQL.
  - Prompt-injection handling for questions and documents, with a canary for leaked instructions.
  - Rate limits, daily quotas and global spend caps.

  See [docs/security.md](docs/security.md).
- **Reliable storage:** original uploads, redacted extracted text, chunks, embeddings and
  processing status are kept in Postgres. Failed documents can be reprocessed without
  re-uploading, and identical re-uploads reuse the existing document.
- **Anonymous workspaces:** each visitor gets a private, expiring workspace via a signed cookie and
  can also query a shared, read-only demo corpus of Kubernetes documentation.
- **Evaluation:** a 58-question dataset (factual, multi-hop, follow-up, unanswerable and
  adversarial), deterministic retrieval and behaviour metrics, and an LLM judge for correctness and
  faithfulness.

| Answer with an expanded citation | Documents and processing status | Mobile, dark theme |
| --- | --- | --- |
| ![Answer citing an uploaded runbook, with the source card expanded](docs/screenshots/answer-with-citations.png) | ![Documents view with upload area and demo library](docs/screenshots/documents.png) | ![Mobile layout in dark mode](docs/screenshots/mobile-dark.png) |

## Architecture

```mermaid
flowchart LR
    Browser["Browser<br/>React SPA"] -- "HTTPS, signed cookie" --> API

    subgraph Service["Single web service (Docker)"]
        API["FastAPI<br/>sessions · documents · conversations · chat"]
        Guards["Guardrails<br/>validation · PII redaction · moderation · limits · spend caps"]
        Pipeline["Answer pipeline<br/>context → rewrite → search → generate → moderate → validate"]
        Worker["Ingestion worker<br/>parse → redact → chunk → moderate → embed"]
        API --> Guards --> Pipeline
        API -- "queue upload" --> Worker
    end

    Pipeline -- "Responses API, embeddings, moderation" --> OpenAI[(OpenAI API)]
    Worker -- "embeddings, moderation" --> OpenAI
    Pipeline -- "vector + full-text search,<br/>owner-scoped" --> DB
    Worker -- "chunks, vectors, status" --> DB
    Guards -- "usage events" --> DB
    Pipeline -- "messages, summaries" --> DB
    DB[("PostgreSQL + pgvector<br/>guests · documents · originals · chunks ·<br/>conversations · messages · usage")]
```

**Request flow for a question:**

1. The question is normalised and checked against limits and the spend cap. High-risk PII is
   redacted, and the question is moderated: blocked, self-harm support, sensitive (educational
   mode), or allowed.
2. If the request continues a conversation, it loads that conversation's recent messages and
   rolling summary, after checking that it belongs to the current workspace. Follow-ups are
   rewritten into standalone queries.
3. Retrieval:
   - Whole-document requests read the target document.
   - Other questions use dense search (hybrid is configurable), plus the documents cited in the
     previous answer.
   - Search is restricted to the guest's ready, non-withheld passages and the shared corpus.
4. Passages below the relevance threshold are dropped, so off-topic questions go to the model
   without sources and can be answered from general knowledge.
5. The model receives escaped, labelled sources and the conversation, both marked as untrusted
   data, and returns a structured reply: documents, general_knowledge, clarification or
   insufficient_evidence.
6. Before anything is returned, the output goes through:
   - a canary check;
   - moderation of the answer;
   - citation and quote validation for document answers, plus citation stripping for the other
     kinds;
   - PII redaction.
7. Only after success are the user and assistant messages saved, with citations and retrieval
   details. Every model call's usage is recorded, even for failed requests.

More detail: [docs/architecture.md](docs/architecture.md).

### Technology choices

| Concern | Choice | Why |
| --- | --- | --- |
| API | FastAPI (async) | Typed request validation, async I/O for model and database calls |
| Frontend | React + Vite + TypeScript, served by FastAPI | One deployable service, no Node server |
| LLM | OpenAI Responses API, `gpt-5.4-mini` (configurable) | Structured outputs, low cost, no GPUs to run |
| Embeddings | `text-embedding-3-small` (1536-d) | About $0.02 per 1M tokens; good quality for its cost |
| Vector + data store | PostgreSQL + pgvector (HNSW) + full-text search | One database for app data, vectors and keyword search |
| Orchestration | Plain async pipeline | The original LangGraph graph was linear; explicit code is easier to test |
| Background jobs | Postgres queue (`FOR UPDATE SKIP LOCKED`) + in-process worker | No Redis or Ray; jobs survive restarts |
| Hosting | Render (Docker web service) + Neon (Postgres) | Low fixed cost; see [deployment](docs/deployment.md) |

**Main trade-offs:**

- No knowledge graph: Neo4j retrieval was dropped. The retriever has a single entry point where a
  graph source could be added if evaluation shows multi-hop questions need it.
- No OCR: scanned, image-only PDFs are rejected with a clear message.
- Streaming shows checked segments, not raw tokens. Each sentence-sized segment passes
  moderation, PII redaction and the canary check before it appears, which costs a little
  latency per segment. Citation validation can only run on the complete answer, so a
  streamed draft can still be withdrawn at the end; the UI labels it when that happens.
- In-memory rate limiting assumes a single instance. Quotas and spend caps are stored in Postgres.

## Running locally

Requirements: Python 3.12+, Node 22+, Docker.

```bash
docker compose up -d                 # PostgreSQL 17 + pgvector on localhost:5434
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env                 # then set OPENAI_API_KEY and SESSION_SECRET
alembic upgrade head
python -m app.cli seed eval/corpus   # optional: load the shared demo corpus (~$0.002 of embeddings)
uvicorn app.main:app --reload        # API on http://localhost:8000

cd frontend && npm install && npm run dev   # UI on http://localhost:5173 (proxies /api)
```

To serve the built UI from FastAPI instead, run `npm run build` and copy `frontend/dist` to
`backend/app/static`, or set `STATIC_DIR`.

### Configuration

All settings are environment variables; [`.env.example`](.env.example) lists them with defaults.
The most important ones:

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | Postgres connection string (provider URLs with `sslmode=require` are accepted) |
| `OPENAI_API_KEY` | Server-side only; never sent to the browser |
| `SESSION_SECRET` | Signs guest cookies |
| `CHAT_MODEL`, `EMBEDDING_MODEL`, `*_PRICE` | Models and per-token prices used for cost accounting |
| `RETRIEVAL_MODE`, `RETRIEVAL_TOP_K`, `MIN_RELEVANCE`, `USE_QUERY_REWRITE`, `USE_HYDE` | Retrieval behaviour |
| `DAILY_BUDGET_USD`, `MONTHLY_BUDGET_USD` | Global spend caps; model calls stop once reached |
| `DAILY_QUESTIONS_PER_GUEST`, `DAILY_UPLOADS_PER_GUEST`, `RATE_LIMIT_PER_MINUTE` | Per-visitor limits |

## Tests

```bash
pytest                                   # backend: unit + integration (needs the docker-compose DB)
ruff check backend eval && ruff format --check backend eval
cd frontend && npm test && npm run typecheck
```

The backend suite covers parsing, chunking, upload validation, retrieval (including cross-guest
isolation), citation validation, insufficient-evidence handling, prompt-injection cases, OpenAI
error handling (timeouts, 429, 5xx, truncated output), quotas, spend caps and static serving.
Model calls use a deterministic fake or a mocked HTTP transport, so the suite needs no API key.
CI runs everything on every push.

## Evaluation

```bash
python -m eval.run --experiment baseline --retrieval-only   # retrieval metrics, < $0.01
python -m eval.run --experiment dense-rewrite               # full run with the LLM judge
python -m eval.report                                       # result tables
```

The methodology, dataset construction, metrics, limitations and results are in
[docs/evaluation.md](docs/evaluation.md). Raw outputs go to `eval/results/<run>/`.

## Costs and limits

The defaults keep a public demo within a few dollars a month: a $0.50 daily and $5 monthly spend
cap, 10 questions and 20 uploads per visitor per day, 10 documents of up to 5 MB each, and 10
requests per minute. See [docs/deployment.md](docs/deployment.md#costs) for the cost breakdown.

## Limitations

- The evaluation is small (65 questions, one domain, single runs, one author); see its
  limitations before generalising the numbers.
- General-knowledge answers come from the model's training data and are not verified against
  any source. They are labelled, but they can still be wrong.
- Moderation flags topics, not intent, and PII detection is pattern-based (no names or
  addresses). Both reduce risk but are not complete; see [docs/security.md](docs/security.md).
- Given only general documents, the model occasionally applies them to a specific situation the
  documents do not mention (for example, inferring a retention period for "your" report from
  generic defaults). Citations show where the claim came from, but this inference is not detected.
- Questions needing facts from two different documents can fail when top-5 retrieval only
  surfaces one of them.
- Scanned PDFs (OCR), images, tables inside PDFs (extracted as plain text) and spreadsheets are not
  supported.
- Prompt-injection defences reduce risk but cannot eliminate it. The design limits the impact: no
  tools, no cross-user data, validated output.
- Guest workspaces are tied to a browser cookie; there are no accounts or recovery.
- One application instance is assumed: the rate limiter and ingestion worker run in-process.
- On Render's free tier the service sleeps when idle; the first request can take about a minute.

## License and attribution

MIT — see [LICENSE](LICENSE). Portions are adapted from
[scalable-rag-pipeline](https://github.com/FareedKhan-dev/scalable-rag-pipeline) © 2025 Fareed Khan
(MIT). The demo and evaluation corpus is derived from the
[Kubernetes documentation](https://github.com/kubernetes/website) © The Kubernetes Authors,
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); see
[eval/corpus/ATTRIBUTION.md](eval/corpus/ATTRIBUTION.md).
