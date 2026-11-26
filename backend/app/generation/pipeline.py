import logging
import re
import secrets
import time
import uuid
from dataclasses import dataclass, field, replace
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.conversations import ConversationContext
from app.errors import ServiceUnavailable
from app.generation.citations import MARKER, Citation, validate_answer
from app.generation.prompts import GeneratedAnswer, answer_instructions, build_prompt
from app.generation.streaming import EventSink, SafeAnswerStreamer
from app.guardrails.injection import (
    output_directives,
    remove_directed_text,
    scan_for_injection,
)
from app.guardrails.pii import ALL_TYPES, HIGH_RISK, redact_pii
from app.guardrails.safety import (
    BLOCKED_MESSAGE,
    SAFETY_UNAVAILABLE_MESSAGE,
    SELF_HARM_MESSAGE,
    SENSITIVE_TOPIC_RULES,
    UNSAFE_OUTPUT_MESSAGE,
    InputRisk,
    assess_input,
    output_is_unsafe,
)
from app.llm.client import LLMError, OpenAIService, Usage
from app.retrieval.documents import (
    document_passages,
    is_overview_request,
    resolve_target_document,
)
from app.retrieval.query import condense_question, hypothetical_passage
from app.retrieval.search import RetrievalMode, RetrievedChunk, search

logger = logging.getLogger(__name__)

INSUFFICIENT_EVIDENCE_MESSAGE = (
    "I couldn't find enough information in the available documents to answer that."
)
OUT_OF_SCOPE_MESSAGE = "I can't share or change my instructions."
SENSITIVE_WARNING = "This topic is sensitive, so only general educational information is given."
FOCUSED_RESULTS = 2


class AnswerStatus(StrEnum):
    ANSWERED = "answered"
    GENERAL_KNOWLEDGE = "general_knowledge"
    NEEDS_CLARIFICATION = "needs_clarification"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    REFUSED = "refused"
    SUPPORT = "support"


@dataclass(frozen=True)
class PipelineConfig:
    mode: RetrievalMode
    top_k: int
    candidates: int
    rrf_k: int
    min_relevance: float
    use_query_rewrite: bool
    use_hyde: bool
    moderation_fail_closed: bool = True
    unsafe_score_threshold: float = 0.5

    @classmethod
    def from_settings(cls, settings: Settings, **overrides) -> "PipelineConfig":
        base = cls(
            mode=RetrievalMode(settings.retrieval_mode),
            top_k=settings.retrieval_top_k,
            candidates=settings.retrieval_candidates,
            rrf_k=settings.rrf_k,
            min_relevance=settings.min_relevance,
            use_query_rewrite=settings.use_query_rewrite,
            use_hyde=settings.use_hyde,
            moderation_fail_closed=settings.moderation_fail_closed,
            unsafe_score_threshold=settings.unsafe_score_threshold,
        )
        return replace(base, **overrides)


@dataclass
class AnswerResult:
    status: AnswerStatus
    answer: str
    question: str = ""
    citations: list[Citation] = field(default_factory=list)
    retrieved: list[RetrievedChunk] = field(default_factory=list)
    search_query: str = ""
    warnings: list[str] = field(default_factory=list)
    query_usage: list[Usage] = field(default_factory=list)
    generation_usage: Usage | None = None
    latency_ms: int = 0
    timings_ms: dict[str, int] = field(default_factory=dict)

    @property
    def cost_usd(self) -> float:
        usages = [*self.query_usage, *([self.generation_usage] if self.generation_usage else [])]
        return sum(usage.cost_usd for usage in usages)


UsageLog = list[tuple[str, Usage]]


@dataclass
class RetrievedContext:
    search_query: str
    chunks: list[RetrievedChunk]
    usage: list[Usage]
    whole_document: bool = False


def _merge(primary: list[RetrievedChunk], extra: list[RetrievedChunk], limit: int):
    seen = {chunk.chunk_id for chunk in primary}
    merged = list(primary)
    for chunk in extra:
        if chunk.chunk_id not in seen:
            merged.append(chunk)
            seen.add(chunk.chunk_id)
    return merged[:limit]


async def retrieve_context(
    session: AsyncSession,
    llm: OpenAIService,
    *,
    guest_id: uuid.UUID,
    question: str,
    context: ConversationContext,
    config: PipelineConfig,
    max_question_chars: int,
    document_ids: list[uuid.UUID] | None = None,
    usage_log: UsageLog | None = None,
) -> RetrievedContext:
    """Rewrite using the conversation, then search; whole-document questions read the document."""
    usage_log = usage_log if usage_log is not None else []
    usage: list[Usage] = []

    def track(item: Usage | None) -> None:
        if item is not None:
            usage.append(item)
            usage_log.append(("query", item))

    search_query = question
    history = context.history()
    if config.use_query_rewrite and history:
        search_query, rewrite_usage = await condense_question(
            llm, question, history, max_question_chars
        )
        track(rewrite_usage)

    if is_overview_request(search_query) and not document_ids:
        target = await resolve_target_document(
            session, guest_id, search_query, context.focus_document_ids
        )
        if target is not None:
            passages = await document_passages(session, guest_id, target, config.top_k + 3)
            if passages:
                return RetrievedContext(search_query, passages, usage, whole_document=True)

    dense_text = search_query
    if config.use_hyde:
        passage, hyde_usage = await hypothetical_passage(llm, search_query)
        dense_text = f"{search_query}\n\n{passage}"
        track(hyde_usage)

    [query_embedding], embed_usage = await llm.embed([dense_text])
    track(embed_usage)

    common = {
        "guest_id": guest_id,
        "query_text": search_query,
        "query_embedding": query_embedding,
        "mode": config.mode,
        "candidates": config.candidates,
        "rrf_k": config.rrf_k,
    }
    chunks = await search(session, top_k=config.top_k, document_ids=document_ids, **common)

    # Follow-ups usually concern the documents the previous answer cited.
    focus = [d for d in context.focus_document_ids if not document_ids or d in document_ids]
    if focus:
        focused = await search(session, top_k=FOCUSED_RESULTS, document_ids=focus, **common)
        relevant = [c for c in focused if c.similarity >= config.min_relevance]
        chunks = _merge(relevant, chunks, config.top_k)
    return RetrievedContext(search_query, chunks, usage)


async def _moderate(llm: OpenAIService, text: str, fail_closed: bool):
    try:
        [result] = await llm.moderate([text])
        return result
    except LLMError as exc:
        logger.warning("Moderation unavailable (fail_closed=%s)", fail_closed)
        if fail_closed:
            raise ServiceUnavailable(SAFETY_UNAVAILABLE_MESSAGE) from exc
        return None


def _strip_markers(text: str) -> str:
    return re.sub(r"[ \t]*" + MARKER.pattern, "", text).strip()


async def answer_question(
    session: AsyncSession,
    llm: OpenAIService,
    *,
    guest_id: uuid.UUID,
    question: str,
    context: ConversationContext | None = None,
    config: PipelineConfig,
    max_question_chars: int,
    document_ids: list[uuid.UUID] | None = None,
    usage_log: UsageLog | None = None,
    on_event: EventSink | None = None,
) -> AnswerResult:
    """Answer from documents when they support it, otherwise from labelled general knowledge.

    Each model call's usage is appended to `usage_log` as soon as it completes, so callers can
    account for spend even if a later step fails. With `on_event`, progress ("status") and
    checked answer segments ("delta") are emitted while the answer is generated.
    """

    async def notify(name: str, data: dict) -> None:
        if on_event is not None:
            await on_event(name, data)

    started = time.perf_counter()
    timings: dict[str, int] = {}
    usage_log = usage_log if usage_log is not None else []
    context = context or ConversationContext()
    question, question_pii = redact_pii(question, HIGH_RISK)

    def finish(result: AnswerResult) -> AnswerResult:
        result.question = question
        if question_pii:
            result.warnings.append("Sensitive numbers in your question were redacted.")
        result.latency_ms = round((time.perf_counter() - started) * 1000)
        result.timings_ms = timings
        return result

    if scan_for_injection(question).exfiltration:
        logger.info("Refused prompt-exfiltration attempt")
        return finish(AnswerResult(AnswerStatus.REFUSED, OUT_OF_SCOPE_MESSAGE))

    verdict = await _moderate(llm, question, config.moderation_fail_closed)
    risk = assess_input(verdict) if verdict else InputRisk.ALLOW
    if risk == InputRisk.BLOCK:
        return finish(AnswerResult(AnswerStatus.REFUSED, BLOCKED_MESSAGE))
    if risk == InputRisk.SELF_HARM:
        return finish(AnswerResult(AnswerStatus.SUPPORT, SELF_HARM_MESSAGE))

    step = time.perf_counter()
    await notify("status", {"stage": "searching"})
    retrieved = await retrieve_context(
        session,
        llm,
        guest_id=guest_id,
        question=question,
        context=context,
        config=config,
        max_question_chars=max_question_chars,
        document_ids=document_ids,
        usage_log=usage_log,
    )
    timings["retrieval"] = round((time.perf_counter() - step) * 1000)
    step = time.perf_counter()

    chunks = retrieved.chunks
    if not chunks or max(chunk.similarity for chunk in chunks) < config.min_relevance:
        chunks = []

    result = AnswerResult(
        AnswerStatus.INSUFFICIENT_EVIDENCE,
        INSUFFICIENT_EVIDENCE_MESSAGE,
        retrieved=chunks,
        search_query=retrieved.search_query,
        query_usage=retrieved.usage,
    )
    if risk == InputRisk.SENSITIVE:
        result.warnings.append(SENSITIVE_WARNING)

    canary = secrets.token_hex(8)
    prompt, flagged = build_prompt(question, chunks, context.render())
    if flagged:
        result.warnings.append(
            "Some retrieved passages contain instruction-like text and were treated as data only."
        )
    rules = SENSITIVE_TOPIC_RULES if risk == InputRisk.SENSITIVE else None
    instructions = answer_instructions(canary, rules)
    await notify("status", {"stage": "writing", "sources": len(chunks)})
    if on_event is None:
        generated, usage = await llm.generate_structured(
            instructions=instructions, prompt=prompt, schema=GeneratedAnswer
        )
    else:
        streamer = SafeAnswerStreamer(
            llm,
            question=question,
            sources_text=" ".join(chunk.text for chunk in chunks),
            canary=canary,
            unsafe_threshold=config.unsafe_score_threshold,
            emit=on_event,
        )
        try:
            generated, usage = await llm.stream_structured(
                instructions=instructions,
                prompt=prompt,
                schema=GeneratedAnswer,
                on_text=streamer.feed,
            )
        except BaseException:
            await streamer.cancel()
            raise
        await streamer.finish()
    result.generation_usage = usage
    usage_log.append(("chat", usage))
    timings["generation"] = round((time.perf_counter() - step) * 1000)
    await notify("status", {"stage": "checking"})

    if canary in generated.answer or any(canary in c.quote for c in generated.citations):
        logger.warning("Blocked an answer that leaked the instruction canary")
        result.status, result.answer = AnswerStatus.REFUSED, OUT_OF_SCOPE_MESSAGE
        return finish(result)

    output_verdict = await _moderate(llm, generated.answer, config.moderation_fail_closed)
    if output_verdict and output_is_unsafe(output_verdict, config.unsafe_score_threshold):
        logger.warning("Blocked a generated answer flagged by moderation")
        result.status, result.answer = AnswerStatus.REFUSED, UNSAFE_OUTPUT_MESSAGE
        return finish(result)

    match generated.kind:
        case "documents":
            validated = validate_answer(generated, chunks)
            if validated.invalid_markers:
                logger.info("Removed citations to unknown sources: %s", validated.invalid_markers)
            if validated.removed_tail:
                logger.info("Removed %s characters of uncited text", len(validated.removed_tail))
            if not validated.grounded:
                return finish(result)
            result.status = AnswerStatus.ANSWERED
            result.answer, answer_pii = redact_pii(validated.answer, HIGH_RISK)
            result.citations = validated.citations
            if validated.unverified_quotes:
                result.warnings.append(
                    "Some quoted passages could not be matched exactly to the source."
                )
        case "general_knowledge":
            result.status = AnswerStatus.GENERAL_KNOWLEDGE
            result.answer, answer_pii = redact_pii(_strip_markers(generated.answer), ALL_TYPES)
        case "clarification":
            result.status = AnswerStatus.NEEDS_CLARIFICATION
            result.answer, answer_pii = redact_pii(_strip_markers(generated.answer), HIGH_RISK)
        case _:
            return finish(result)

    if answer_pii:
        result.warnings.append("Personal or secret identifiers were removed from the answer.")
    directed = output_directives(question)
    if directed:
        sources_text = " ".join(chunk.text for chunk in chunks)
        result.answer, removed = remove_directed_text(result.answer, directed, sources_text)
        if removed:
            result.warnings.append(
                "Ignored a request in the question about how to word the answer."
            )
    return finish(result)
