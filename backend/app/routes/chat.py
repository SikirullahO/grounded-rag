import asyncio
import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_guest
from app.config import Settings, get_settings
from app.db import get_session
from app.deps import get_llm, get_rate_limiter
from app.errors import ServiceUnavailable
from app.generation.pipeline import AnswerResult, AnswerStatus, PipelineConfig, answer_question
from app.guardrails.questions import normalize_question
from app.guardrails.rate_limit import RateLimiter
from app.llm.client import LLMError, OpenAIService, Usage
from app.models import Guest
from app.retrieval.query import MAX_HISTORY_TURNS, HistoryTurn
from app.usage import ensure_budget_available, ensure_guest_quota, record_usage

router = APIRouter(prefix="/chat", tags=["chat"])

REQUEST_TIMEOUT_SECONDS = 90
PASSAGE_PREVIEW_CHARS = 1200


class ChatRequest(BaseModel):
    question: str = Field(max_length=4000)
    history: list[HistoryTurn] = Field(default_factory=list, max_length=2 * MAX_HISTORY_TURNS)
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)


class CitationOut(BaseModel):
    id: str
    document_id: uuid.UUID
    filename: str
    title: str | None
    page: int | None
    heading: str | None
    quote: str | None
    passage: str


class ChatResponse(BaseModel):
    status: AnswerStatus
    answer: str
    citations: list[CitationOut]
    search_query: str
    warnings: list[str]
    retrieved_count: int
    latency_ms: int
    cost_usd: float


def to_response(result: AnswerResult) -> ChatResponse:
    return ChatResponse(
        status=result.status,
        answer=result.answer,
        citations=[
            CitationOut(
                id=citation.source_id,
                document_id=citation.chunk.document_id,
                filename=citation.chunk.filename,
                title=citation.chunk.title,
                page=citation.chunk.page,
                heading=citation.chunk.heading,
                quote=citation.quote,
                passage=citation.chunk.text[:PASSAGE_PREVIEW_CHARS],
            )
            for citation in result.citations
        ],
        search_query=result.search_query,
        warnings=result.warnings,
        retrieved_count=len(result.retrieved),
        latency_ms=result.latency_ms,
        cost_usd=round(result.cost_usd, 6),
    )


@router.post("", response_model=ChatResponse)
async def chat(
    request: ChatRequest,
    guest: Guest = Depends(current_guest),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    llm: OpenAIService = Depends(get_llm),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> ChatResponse:
    question = normalize_question(request.question, settings.max_question_chars)
    limiter.hit(f"chat:{guest.id}", settings.rate_limit_per_minute, 60)
    await ensure_guest_quota(session, guest.id, "chat", settings.daily_questions_per_guest)
    await ensure_budget_available(session, settings)

    guest_id = guest.id
    usage_log: list[tuple[str, Usage]] = []
    try:
        async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
            result = await answer_question(
                session,
                llm,
                guest_id=guest.id,
                question=question,
                history=request.history,
                config=PipelineConfig.from_settings(settings),
                max_question_chars=settings.max_question_chars,
                document_ids=request.document_ids,
                usage_log=usage_log,
            )
    except LLMError as exc:
        raise ServiceUnavailable(exc.user_message) from exc
    except TimeoutError as exc:
        raise ServiceUnavailable("The request took too long. Please try again.") from exc
    finally:
        await _record(session, guest_id, usage_log)
    return to_response(result)


async def _record(
    session: AsyncSession, guest_id: uuid.UUID, usage_log: list[tuple[str, Usage]]
) -> None:
    """Record every model call, plus exactly one "chat" event per question for quotas."""
    await session.rollback()
    generation = [usage for operation, usage in usage_log if operation == "chat"]
    for operation, usage in usage_log:
        if operation != "chat":
            await record_usage(session, guest_id, operation, usage)
    await record_usage(session, guest_id, "chat", generation[0] if generation else None)
