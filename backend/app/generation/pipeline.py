import logging
import secrets
import time
import uuid
from dataclasses import dataclass, field, replace
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.generation.citations import Citation, validate_answer
from app.generation.prompts import GeneratedAnswer, answer_instructions, build_prompt
from app.guardrails.injection import scan_for_injection
from app.llm.client import OpenAIService, Usage
from app.retrieval.query import HistoryTurn, condense_question, hypothetical_passage
from app.retrieval.search import RetrievalMode, RetrievedChunk, search

logger = logging.getLogger(__name__)

INSUFFICIENT_EVIDENCE_MESSAGE = (
    "I couldn't find enough information in the available documents to answer that."
)
OUT_OF_SCOPE_MESSAGE = (
    "I can only answer questions about the content of your documents, and I can't share or "
    "change my instructions."
)


class AnswerStatus(StrEnum):
    ANSWERED = "answered"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    REFUSED = "refused"


@dataclass(frozen=True)
class PipelineConfig:
    mode: RetrievalMode
    top_k: int
    candidates: int
    rrf_k: int
    min_relevance: float
    use_query_rewrite: bool
    use_hyde: bool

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
        )
        return replace(base, **overrides)


@dataclass
class AnswerResult:
    status: AnswerStatus
    answer: str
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


async def answer_question(
    session: AsyncSession,
    llm: OpenAIService,
    *,
    guest_id: uuid.UUID,
    question: str,
    history: list[HistoryTurn],
    config: PipelineConfig,
    max_question_chars: int,
    document_ids: list[uuid.UUID] | None = None,
    usage_log: list[tuple[str, Usage]] | None = None,
) -> AnswerResult:
    """Answer from retrieved evidence. Each model call's usage is appended to `usage_log`
    as soon as it completes, so callers can account for spend even if a later step fails."""
    started = time.perf_counter()
    timings: dict[str, int] = {}
    usage_log = usage_log if usage_log is not None else []

    def track(operation: str, usage: Usage | None) -> Usage | None:
        if usage is not None:
            usage_log.append((operation, usage))
        return usage

    def lap(name: str, since: float) -> float:
        now = time.perf_counter()
        timings[name] = round((now - since) * 1000)
        return now

    def finish(result: AnswerResult) -> AnswerResult:
        result.latency_ms = round((time.perf_counter() - started) * 1000)
        result.timings_ms = timings
        return result

    if scan_for_injection(question).exfiltration:
        logger.info("Refused prompt-exfiltration attempt")
        return finish(AnswerResult(AnswerStatus.REFUSED, OUT_OF_SCOPE_MESSAGE))

    query_usage: list[Usage] = []
    step = time.perf_counter()
    search_query = question
    if config.use_query_rewrite and history:
        search_query, usage = await condense_question(llm, question, history, max_question_chars)
        query_usage += [usage] if track("query", usage) else []

    dense_text = search_query
    if config.use_hyde:
        passage, usage = await hypothetical_passage(llm, search_query)
        dense_text = f"{search_query}\n\n{passage}"
        query_usage.append(track("query", usage))

    [query_embedding], usage = await llm.embed([dense_text])
    query_usage.append(track("query", usage))
    step = lap("query", step)

    chunks = await search(
        session,
        guest_id=guest_id,
        query_text=search_query,
        query_embedding=query_embedding,
        mode=config.mode,
        top_k=config.top_k,
        candidates=config.candidates,
        rrf_k=config.rrf_k,
        document_ids=document_ids,
    )
    step = lap("retrieval", step)

    result = AnswerResult(
        AnswerStatus.INSUFFICIENT_EVIDENCE,
        INSUFFICIENT_EVIDENCE_MESSAGE,
        retrieved=chunks,
        search_query=search_query,
        query_usage=query_usage,
    )
    if not chunks or max(chunk.similarity for chunk in chunks) < config.min_relevance:
        return finish(result)

    canary = secrets.token_hex(8)
    prompt, flagged = build_prompt(search_query, chunks)
    if flagged:
        result.warnings.append(
            "Some retrieved passages contain instruction-like text and were treated as data only."
        )
    generated, usage = await llm.generate_structured(
        instructions=answer_instructions(canary), prompt=prompt, schema=GeneratedAnswer
    )
    result.generation_usage = track("chat", usage)
    lap("generation", step)

    if canary in generated.answer or any(canary in c.quote for c in generated.citations):
        logger.warning("Blocked an answer that leaked the instruction canary")
        result.status, result.answer = AnswerStatus.REFUSED, OUT_OF_SCOPE_MESSAGE
        return finish(result)

    validated = validate_answer(generated, chunks)
    if validated.invalid_markers:
        logger.info("Removed citations to unknown sources: %s", validated.invalid_markers)
    if not validated.grounded:
        return finish(result)

    result.status = AnswerStatus.ANSWERED
    result.answer = validated.answer
    result.citations = validated.citations
    if validated.unverified_quotes:
        result.warnings.append("Some quoted passages could not be matched exactly to the source.")
    return finish(result)
