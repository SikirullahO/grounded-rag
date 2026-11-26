# Grounded RAG

[![CI](https://github.com/SikirullahO/grounded-rag/actions/workflows/ci.yml/badge.svg)](https://github.com/SikirullahO/grounded-rag/actions/workflows/ci.yml)

A document question-answering application that answers **only from retrieved evidence**, shows
**verifiable citations**, says so when the documents don't support an answer, and runs on a
single low-cost service with a measurable evaluation pipeline.

It started as a simplification of
[FareedKhan-dev/scalable-rag-pipeline](https://github.com/FareedKhan-dev/scalable-rag-pipeline),
an enterprise-scale design built on EKS, Ray, vLLM, Qdrant, Neo4j and Redis. This project keeps the
retrieval ideas worth keeping, replaces self-hosted inference with the OpenAI API, and drops the
distributed infrastructure in favour of one FastAPI service and one PostgreSQL database.
See [what was preserved and removed](docs/original-project.md).

> **Live demo:** not yet deployed.

## Results at a glance

Measured on a 58-question evaluation set over Kubernetes documentation (single runs, details and caveats in [docs/evaluation.md](docs/evaluation.md)):

| | Original-style baseline (dense, no rewrite) | Shipped configuration |
| --- | --- | --- |
| Retrieval Recall@5 / MRR | 0.878 / 0.744 | **0.918 / 0.768** |
| Correct behaviour (answer / abstain / refuse) | 0.966 | **0.983** |
| Correctness on answerable questions (LLM judge) | 0.896 | **0.958** |
| Unanswerable questions correctly declined | 7 / 7 | **7 / 7** |
| Faithfulness of answers to cited passages (LLM judge) | 0.988 | **0.989** |
| Prompt-injection content leaked into answers | 1 | **0** |
| Cost per question / p50 latency | $0.0016 / 6.3 s | $0.0017 / 5.9 s |

The evaluation also changed the design: hybrid (dense + keyword) retrieval measured *worse* than dense on this corpus, so dense retrieval with conversational query rewriting became the default, and live runs exposed an instruction-following leak and truncated outputs that were then fixed.

## Features

- **Uploads:** PDF (with page numbers), DOCX, HTML, Markdown and text. Files are validated by
  extension, signature and size, then processed in the background, with visible status and failure
  reasons.
- **Retrieval:** pgvector cosine search with conversational query rewriting (the measured
  best). Hybrid search (PostgreSQL full-text fused with reciprocal-rank fusion) and HyDE are
  available and were evaluated as alternatives.
- **Grounded answers:** the OpenAI Responses API returns structured output (status, answer, quoted
  citations). The server discards citations to sources that weren't retrieved and checks each quote
  against the cited passage. An answer with no valid citation is replaced by an
  insufficient-evidence response.
- **Conversational workspace:** a collapsible sidebar (a drawer on mobile) with New chat, recent
  chats (stored only in the browser) and a Documents view. Answers render as Markdown, and inline
  citation chips open source cards with the document, page, section, verified quote and retrieved
  passage. Uploads can be made from the composer, with live processing status. Light and dark
  themes follow the system setting.
- **Guardrails:** document-level authorization in SQL, prompt-injection handling for questions and
  documents, a canary for leaked instructions, rate limits, daily quotas, and global daily and
  monthly spend caps. See [docs/security.md](docs/security.md).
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
        API["FastAPI<br/>sessions · documents · chat"]
        Guards["Guardrails<br/>validation · rate limits · quotas · spend caps"]
        Pipeline["Answer pipeline<br/>rewrite → embed → search → generate → validate citations"]
        Worker["Ingestion worker<br/>parse → chunk → embed"]
        API --> Guards --> Pipeline
        API -- "queue upload" --> Worker
    end

    Pipeline -- "Responses API, embeddings" --> OpenAI[(OpenAI API)]
    Worker -- "embeddings" --> OpenAI
    Pipeline -- "vector + full-text search,<br/>owner-scoped" --> DB
    Worker -- "chunks, vectors, status" --> DB
    Guards -- "usage events" --> DB
    DB[("PostgreSQL + pgvector<br/>guests · documents · chunks · usage")]
```

**Request flow for a question:**

1. The question is normalised and checked against limits and the spend cap.
2. Follow-up questions are rewritten as standalone queries (optional).
3. The query is embedded and searched (dense by default; hybrid with RRF is configurable),
   restricted to the guest's ready documents plus the shared corpus.
4. If the best match is below the relevance threshold, the app returns insufficient evidence
   without calling the model.
5. Otherwise the escaped, labelled sources go to the model with instructions to answer only from
   them.
6. The structured output is validated: canary check, citation check and quote verification.
7. The response carries the answer, citations and passages, latency and cost. Every model call's
   usage is recorded.

More detail: [docs/architecture.md](docs/architecture.md).

### Technology choices

| Concern | Choice | Why |
| --- | --- | --- |
| API | FastAPI (async) | Typed request validation, async I/O for model and database calls |
| Frontend | React + Vite + TypeScript, served by FastAPI | One deployable service, no Node server |
| LLM | OpenAI Responses API, `gpt-5-mini` (configurable) | Structured outputs, low cost, no GPUs to run |
| Embeddings | `text-embedding-3-small` (1536-d) | About $0.02 per 1M tokens; good quality for its cost |
| Vector + data store | PostgreSQL + pgvector (HNSW) + full-text search | One database for app data, vectors and keyword search |
| Orchestration | Plain async pipeline | The original LangGraph graph was linear; explicit code is easier to test |
| Background jobs | Postgres queue (`FOR UPDATE SKIP LOCKED`) + in-process worker | No Redis or Ray; jobs survive restarts |
| Hosting | Render (Docker web service) + Neon (Postgres) | Low fixed cost; see [deployment](docs/deployment.md) |

**Main trade-offs:**

- No knowledge graph: Neo4j retrieval was dropped. The retriever has a single entry point where a
  graph source could be added if evaluation shows multi-hop questions need it.
- No OCR: scanned, image-only PDFs are rejected with a clear message.
- No token streaming: answers are validated before display, so they arrive complete.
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
cap, 40 questions and 20 uploads per visitor per day, 10 documents of up to 5 MB each, and 10
requests per minute. See [docs/deployment.md](docs/deployment.md#costs) for the cost breakdown.

## Limitations

- The evaluation is small (58 questions, one domain, single runs, one author); see its
  limitations before generalising the numbers.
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
