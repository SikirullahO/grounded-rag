# Security and guardrails

The system treats uploaded documents, retrieved text, chat history and questions as **untrusted
data**. The defences are layered so that no single control, and in particular not the system
prompt, carries the security guarantees on its own. Each control below names the code that
implements it and the tests that cover it.

## Identity and authorization

| Control | Implementation | Tests |
| --- | --- | --- |
| Anonymous guest identity in an HMAC-SHA256 signed, `HttpOnly`, `SameSite=Lax` cookie (`Secure` in production), with fixed expiry | `app/auth.py` | `test_session_and_limits.py` |
| Expired or forged cookies are rejected; expired workspaces are deleted with their documents and chunks | `auth.py`, `ingestion/worker.py` | `test_session_and_limits.py`, `test_documents.py` |
| **Document-level authorization** with one rule (`owner = guest OR shared corpus`) applied inside every SQL query, both for retrieval and for document APIs | `app/access.py`, `retrieval/search.py`, `routes/documents.py` | `test_retrieval.py::test_retrieval_never_returns_another_guests_documents`, `test_documents.py::test_guests_cannot_see_or_delete_each_others_documents`, `test_chat.py::test_chat_never_uses_other_guests_documents` |
| Another guest's document returns 404, not 403, so its existence isn't revealed; shared documents are read-only | `routes/documents.py` | `test_documents.py` |
| Cross-site state-changing requests are rejected by an Origin check, in addition to SameSite cookies | `guardrails/origin.py` | `test_session_and_limits.py::test_cross_site_post_is_rejected` |

## Input validation

| Control | Implementation |
| --- | --- |
| Extension allow-list plus content-signature checks (PDF header; DOCX zip containing `word/document.xml`; no binary content in text types) | `guardrails/uploads.py` |
| Size limits: request body checked against `Content-Length` before it is read, file size limit, page limit, chunk limit per document | `guardrails/request_size.py`, `uploads.py`, `ingestion/pipeline.py` |
| DOCX zip-bomb protection (uncompressed size and entry count) | `uploads.py` |
| Filename sanitisation (path components, control and unsafe characters) | `uploads.py` |
| Question normalisation: NFKC, invisible and bidirectional control characters removed, length bounds | `guardrails/questions.py` |
| Pydantic schemas with length limits for history and document filters; malformed requests return 422 | `routes/chat.py` |

## Prompt injection

**Direct injection (in the question):**

- Requests to reveal the system prompt are refused before any model call.
- Other override attempts ("ignore previous instructions…") reach the model only as escaped data
  inside a `<question>` element. The model has no tools and sees only the retrieved sources, so the
  worst outcome is a wrong answer about the user's own or the public documents.

**Indirect injection (in documents):**

- Source text is HTML-escaped, so a document can't close its `<source>` element or forge a new one.
- Chunks matching instruction-override patterns get a `warning` attribute in the prompt, and the user
  sees a notice.
- The instructions declare all sources untrusted.

**Output validation, which doesn't rely on the model behaving:**

- A random per-request canary in the instructions; any answer containing it is blocked.
- Citations must reference sources that were actually retrieved; others are stripped.
- Quotes are verified against the cited passage.
- Answers without a valid citation become "insufficient evidence".

Tests are in `test_prompt_guardrails.py` and `test_chat.py`: canary leak, exfiltration, poisoned
document, hallucinated citations. The evaluation dataset adds adversarial cases measured against
the real model.

**Known limits:** pattern matching misses paraphrased attacks, and a model can still be steered
within the permitted data, for example into a biased summary. The design limits the blast radius
rather than claiming prevention.

## Abuse and cost controls

| Control | Default | Where |
| --- | --- | --- |
| Per-guest request rate (chat, upload) | 10 / minute | `guardrails/rate_limit.py` |
| New guest sessions per IP | 5 / hour | `routes/session.py` |
| Questions per guest per day | 40 | `usage.py` |
| Uploads per guest per day; documents per guest | 20; 10 | `routes/documents.py` |
| **Global spend caps** (all model calls, recorded per call in `usage_events`) | $0.50/day, $5/month | `usage.py` |
| Request timeout for chat | 90 s | `routes/chat.py` |
| OpenAI client timeout and retries | 30 s, 2 retries | `llm/client.py` |

The budget check runs before each question and each ingestion job. Concurrent requests can exceed
the cap by at most a few requests' worth of spend. A monthly budget configured on the OpenAI
project is recommended as an independent backstop.

Client IPs for rate limiting come from `X-Forwarded-For`, trusting only the configured number of
proxy hops (`FORWARDED_IP_HOPS`); the client-controlled left part of the header is ignored.

## Error handling

- OpenAI timeouts, connection errors, 429 and 5xx responses are retried with bounded backoff, then
  surfaced as 503 with a generic message.
- Authentication or request errors are not retried.
- Truncated or unparseable structured output becomes a safe error.
- Unhandled exceptions return a generic 500. Details go to the server log, never to the client.

## Data handling and logging

- The OpenAI key is read from the environment on the server and never sent to the browser. The
  settings object stores it as `SecretStr`.
- Raw uploads are kept only until ingestion finishes; extracted text and embeddings are deleted with
  the document or when the guest expires.
- OpenAI calls use `store=False`.
- Logs record IDs, statuses, counts and error types. They never record document text, questions,
  answers or keys.

## HTTP hardening

Responses carry a strict `Content-Security-Policy` (`default-src 'self'`,
`frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
`Referrer-Policy: no-referrer` and a restrictive `Permissions-Policy`. API documentation is disabled
in production. Static file serving resolves paths within the build directory only.
