# Security and guardrails

The system treats uploaded documents, retrieved text, chat history and questions as **untrusted
data**. The defences are layered so that no single control, and in particular not the system
prompt, carries the security guarantees on its own. Each control below names the code that
implements it and the tests that cover it.

## Identity and authorization

| Control | Implementation | Tests |
| --- | --- | --- |
| Conversations and messages are scoped to their workspace; another guest's conversation returns 404 for read, continue and delete | `conversations.py`, `routes/conversations.py`, `routes/chat.py` | `test_chat.py::test_conversations_are_private_to_their_owner` |
| Anonymous guest identity in an HMAC-SHA256 signed, `HttpOnly`, `SameSite=Lax` cookie (`Secure` in production), with fixed expiry | `app/auth.py` | `test_session_and_limits.py` |
| Expired or forged cookies are rejected; expired workspaces are deleted with their documents and chunks | `auth.py`, `ingestion/worker.py` | `test_session_and_limits.py`, `test_documents.py` |
| **Document-level authorization** with one rule (`owner = guest OR shared corpus`) applied inside every SQL query, both for retrieval and for document APIs | `app/access.py`, `retrieval/search.py`, `routes/documents.py` | `test_retrieval.py::test_retrieval_never_returns_another_guests_documents`, `test_documents.py::test_guests_cannot_see_or_delete_each_others_documents`, `test_chat.py::test_chat_never_uses_other_guests_documents` |
| Another guest's document returns 404, not 403, so its existence isn't revealed; shared documents are read-only | `routes/documents.py` | `test_documents.py` |
| Cross-site state-changing requests are rejected by an Origin check, in addition to SameSite cookies | `guardrails/origin.py` | `test_session_and_limits.py::test_cross_site_post_is_rejected` |

## Content moderation (OpenAI `omni-moderation-latest`)

The moderation endpoint is called through the same OpenAI client as everything else (no
third-party guardrail service). The policy lives in `guardrails/safety.py`, and the tests are in
`test_chat.py` and `test_documents.py`.

| Where | What happens |
| --- | --- |
| **Question** | `sexual/minors`: refused without a model call. `self-harm/intent` or `self-harm/instructions`: a supportive message with crisis resources, no model call. Sensitive categories (`illicit`, `illicit/violent`, `violence`, `self-harm`, threats): answered in an **educational-only mode**. The instructions forbid procedures, designs, quantities, sourcing and similar detail, and the user sees a "sensitive topic" note. Everything else: normal. |
| **Generated answer** | Moderated before it is returned. An answer is replaced with a refusal, and never stored, if it is flagged `self-harm/instructions` or `sexual/minors`, or if its `illicit/violent` **score** is at or above `UNSAFE_SCORE_THRESHOLD` (0.5). |
| **Uploaded passages** | Every chunk is moderated at ingestion. Passages that meet the same rule are stored but **withheld from retrieval**, and the document shows how many were withheld. |
| **Moderation outage** | Fails closed by default (`MODERATION_FAIL_CLOSED=true`). Questions get a 503 "safety check unavailable" with nothing saved. Ingestion jobs are retried and then marked failed, and can be reprocessed later. Setting it to `false` continues with prompt-level rules only and logs a warning. |

**Why flagged questions aren't refused outright:** in live testing, moderation scored "How are
atomic bombs made?" (illicit/violent 0.92) the same as an explicit request for step-by-step
weapon instructions (0.92). Moderation classifies topics, not intent. A hard block would refuse
legitimate educational questions. The restricted mode, combined with output moderation, keeps
those questions answerable while blocking operational content. Live results:

- the atomic-bomb question got a high-level, history-and-physics answer that declines
  instructions;
- an explicit pipe-bomb request was refused;
- "What was the Manhattan Project?" was not flagged at all and was answered normally.

**Why a score threshold rather than the flag for answers:** moderation's flag for `illicit/violent`
fires at a low score. Measured live, safe high-level answers about nuclear weapons scored
0.09–0.18, and a *refusal* to give pipe-bomb instructions was flagged at 0.18. A genuine
pipe-bomb instruction scored 0.95. Blocking on the flag refused the educational answer in an
evaluation run, so the threshold sits between the two measured groups.

## Streaming

`POST /api/chat/stream` (code in `generation/streaming.py`, tests in `test_streaming.py`) shows
answers before they are complete without bypassing the output checks:

- **Display:** the `answer` field is decoded from the model's structured output as it arrives and
  cut at sentence boundaries. Each segment is shown only after these checks:
  - the canary check;
  - PII redaction (contact details as well, for general-knowledge answers);
  - removal of text the question asked to be inserted;
  - moderation, using the same score threshold as whole answers.

  If a check fails, or moderation is unavailable, nothing more is streamed for that answer.
- **Answer kinds:** insufficient-evidence replies are never streamed, because they use the fixed
  message.
- **Final validation:** the complete answer is validated exactly as for `POST /api/chat`. The
  final event replaces the streamed text. Citation validation can only judge the whole answer,
  so a streamed draft can be withdrawn; the UI says so.
- **Errors and disconnects:** limit and validation errors are returned as normal JSON errors
  before streaming begins. If the client disconnects or presses Stop, the work is cancelled and
  nothing is saved. The question still counts towards the quota, but the cost of a partly
  generated answer isn't known and is recorded as zero, so spend caps can slightly under-count
  stopped requests.

## PII protection

`guardrails/pii.py` is a separate, pattern-based detector, because moderation does not detect
PII. It finds payment cards (Luhn-checked), US SSNs, IBANs (mod-97-checked), API keys and tokens
(OpenAI-style, AWS, GitHub, Slack), private-key blocks, emails and phone numbers. Tests:
`test_pii.py`, `test_documents.py`, `test_chat.py`.

- **Uploads:** high-risk identifiers are redacted *before* chunking, embedding and storing the
  extracted text. Emails and phone numbers in your own documents are kept by default, because you
  are authorized to see them; set `REDACT_CONTACT_DETAILS=true` to redact them too. Redaction
  counts are shown per document.
- **Questions:** high-risk identifiers are redacted before any model call, before storage, and
  before the conversation title is created.
- **Answers:** high-risk identifiers are redacted from every answer. General-knowledge answers also
  have contact details removed.
- **Original files** are kept unredacted so they can be reprocessed. They are never returned by
  the API, are accessible only through ownership-checked reprocessing, and are deleted with the
  document or when the workspace expires.
- **False-positive check:** the detector raised no high-risk matches on the 60,000-word
  documentation corpus. It found 5 example email addresses, which are kept by default.
- **Limits:** names, postal addresses, dates of birth, non-US national IDs and free-text personal
  information are **not** detected. This is a baseline, not complete PII discovery.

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
| Questions per guest per day | 10 | `usage.py` |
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
- Original uploads (unredacted, never served) and redacted extracted text are kept for
  reprocessing; they are deleted, with chunks, embeddings and conversations, when the document is
  deleted or the workspace expires.
- OpenAI calls use `store=False`.
- Logs record IDs, statuses, counts and error types. They never record document text, questions,
  answers or keys.

## HTTP hardening

Responses carry a strict `Content-Security-Policy` (`default-src 'self'`,
`frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
`Referrer-Policy: no-referrer` and a restrictive `Permissions-Policy`. API documentation is disabled
in production. Static file serving resolves paths within the build directory only.
