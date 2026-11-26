# Relationship to the original project

This project started from
[FareedKhan-dev/scalable-rag-pipeline](https://github.com/FareedKhan-dev/scalable-rag-pipeline)
(MIT, © 2025 Fareed Khan). The original describes an enterprise "agentic RAG" platform on AWS EKS
with GPU inference. This document records what was inspected, what was kept and what was removed,
and why.

## What the original code actually does

The inventory below comes from reading every source file at the time of the fork, not from the
README's description.

| Capability | Status in the original code |
| --- | --- |
| LangGraph agent | Linear graph: planner → retriever → responder. The planner's `action` (retrieve / direct answer / tool use) is computed but never used for routing. |
| Query rewriting, HyDE | Implemented in `enhancers/` but never called |
| Tools (calculator, Python sandbox, web search, graph search) | `tool_node` exists but is not part of the graph |
| BGE reranker | Model config only; no code uses it |
| DOCX/HTML loaders, metadata enrichment | Implemented but unused; ingestion calls the PDF parser for every file |
| Vector search (Qdrant, BGE-M3) | Wired, but reads `payload['metadata']['filename']` while the indexer writes `payload['filename']` |
| Graph search (Neo4j) | Wired; queries a full-text index that is never created |
| Page numbers in citations | Never populated |
| Semantic cache | Shared across users, so one user could receive an answer derived from another user's documents |
| Retrieval authorization | None; any user's query searches all vectors |
| Tests | None (`make test` targets a missing `tests/` directory) |
| Evaluation | RAGAS script with hard-coded sample data; the reported scores are a placeholder labelled "Example Report Data" |

## Preserved (and where)

| Idea | Implementation here |
| --- | --- |
| FastAPI control plane | `backend/app/main.py`, `routes/` |
| Recursive chunking, 512 tokens / 50 overlap | `ingestion/chunking.py`, now token-based and metadata-aware |
| PDF / DOCX / HTML loaders | `ingestion/parsers.py`, now actually dispatched by type, with page numbers and headings |
| Dense semantic retrieval | pgvector HNSW in `retrieval/search.py` |
| Hybrid retrieval | Dense + PostgreSQL full-text search with reciprocal-rank fusion (replacing vector + graph) |
| Conversational query rewriting | `retrieval/query.py` (prompt adapted from the original) — enabled for follow-ups |
| HyDE | `retrieval/query.py` (prompt adapted from the original) — configurable, kept off by default until measured |
| Citation instruction `[Source: …]` | Replaced by numbered, server-validated citations with verified quotes |
| Async background ingestion | Postgres job queue + in-process worker instead of S3 → Lambda → Ray |
| Rate limiting, JWT-style auth | Signed guest cookie, in-process rate limiter, Postgres-backed quotas and spend caps |
| Chat history | Sent by the client (last six turns) and used only for query rewriting |
| Evaluation intent (RAGAS, LLM judge, golden set) | `eval/`: a dataset grounded in a real corpus, deterministic metrics and a judge; questions adapted from the original `golden.json` are labelled |

## Removed

| Component | Reason |
| --- | --- |
| vLLM, Llama-3 8B/70B, BGE-M3, BGE reranker, Ray Serve | Replaced by the OpenAI API; no GPUs or model weights |
| EKS, Karpenter (CPU/GPU), KubeRay, Helm charts, Terraform | One container on a managed platform is enough for the target scale |
| Qdrant | pgvector in the same Postgres instance as application data |
| Neo4j knowledge graph | See below |
| Redis, semantic cache | Not needed at this scale. The original cache leaked answers across users; a per-user cache could be added later if evaluation shows repeat queries. |
| Kong/Nginx Lua rate limiter | Application-level limits plus Postgres-backed quotas |
| Python code sandbox, web search, calculator | Not part of grounded document Q&A; the sandbox is a large attack surface and web search breaks grounding |
| S3 presigned uploads, Lambda trigger | Direct upload with a size limit; raw bytes are deleted after parsing |
| OpenTelemetry/Prometheus scaffolding | Structured logs are enough for a single service; tracing can be added later |
| Feedback endpoint | It was never registered, and its table did not exist |
| `unstructured` hi-res PDF parsing (Detectron2, Tesseract) | Heavy, slow dependency; `pypdf` covers text PDFs. OCR is listed as a limitation. |

## The knowledge-graph decision

The original graph path extracted `(entity, relation, entity)` triples with an LLM at ingestion and
looked up five neighbour facts per query through a full-text index that was never created. It added
a second database, an LLM call per chunk at ingestion, and an unverified schema, with no evaluation
showing a benefit.

For this project's document Q&A workload, most questions are answered by one or two passages. The
evaluation dataset includes multi-hop questions specifically to test whether dense and keyword
retrieval are enough. If they turn out not to be, a graph source can be added behind
`retrieval/search.py` (for example, entity tables in the same Postgres database) and measured with
the same harness.

## Licensing

The original repository is MIT-licensed, and its copyright notice is kept in [LICENSE](../LICENSE).
Its sample documents (`eval/datasets/true_data`) are third-party content not covered by that
license (a Medium article, a Databricks documentation page and other guides), so they are **not**
redistributed here. The evaluation corpus was rebuilt from the Kubernetes documentation, which is
CC BY 4.0.
