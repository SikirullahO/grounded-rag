import asyncio
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_guest
from app.config import Settings, get_settings
from app.conversations import (
    ConversationContext,
    build_context,
    get_owned_conversation,
    load_messages,
    refresh_summary,
    title_from,
    touch,
)
from app.db import get_session
from app.deps import get_llm, get_rate_limiter
from app.errors import NotFound, ServiceUnavailable
from app.generation.pipeline import AnswerResult, AnswerStatus, PipelineConfig, answer_question
from app.guardrails.questions import normalize_question
from app.guardrails.rate_limit import RateLimiter
from app.llm.client import LLMError, OpenAIService, Usage
from app.models import Conversation, Guest, Message
from app.retrieval.query import MAX_HISTORY_TURNS, HistoryTurn
from app.usage import ensure_budget_available, ensure_guest_quota, record_usage

router = APIRouter(prefix="/chat", tags=["chat"])

REQUEST_TIMEOUT_SECONDS = 90
PASSAGE_PREVIEW_CHARS = 1200


class ChatRequest(BaseModel):
    question: str = Field(max_length=4000)
    conversation_id: uuid.UUID | None = None
    # Only used without a conversation_id (stateless clients); stored history takes precedence.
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
    conversation_id: uuid.UUID | None = None
    message_id: int | None = None
    created_at: datetime | None = None


def citations_out(result: AnswerResult) -> list[CitationOut]:
    return [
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
    ]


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
    guest_id = guest.id
    limiter.hit(f"chat:{guest_id}", settings.rate_limit_per_minute, 60)
    await ensure_guest_quota(session, guest_id, "chat", settings.daily_questions_per_guest)
    await ensure_budget_available(session, settings)

    conversation: Conversation | None = None
    messages: list[Message] = []
    if request.conversation_id is not None:
        conversation = await get_owned_conversation(session, guest_id, request.conversation_id)
        if conversation is None:
            raise NotFound("Conversation not found.")
        messages = await load_messages(session, conversation.id)

    usage_log: list[tuple[str, Usage]] = []
    try:
        async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
            if conversation is not None:
                summary_usage = await refresh_summary(llm, conversation, messages)
                if summary_usage:
                    usage_log.append(("query", summary_usage))
                context = build_context(conversation, messages)
            else:
                context = ConversationContext(recent=request.history[-MAX_HISTORY_TURNS:])
            result = await answer_question(
                session,
                llm,
                guest_id=guest_id,
                question=question,
                context=context,
                config=PipelineConfig.from_settings(settings),
                max_question_chars=settings.max_question_chars,
                document_ids=request.document_ids,
                usage_log=usage_log,
            )
    except LLMError as exc:
        await _record_failed(session, guest_id, usage_log)
        raise ServiceUnavailable(exc.user_message) from exc
    except TimeoutError as exc:
        await _record_failed(session, guest_id, usage_log)
        raise ServiceUnavailable("The request took too long. Please try again.") from exc
    except ServiceUnavailable:
        await _record_failed(session, guest_id, usage_log)
        raise

    citations = citations_out(result)
    if conversation is None:
        conversation = Conversation(
            id=uuid.uuid4(), guest_id=guest_id, title=title_from(result.question)
        )
        session.add(conversation)
        await session.flush()
    touch(conversation)
    session.add(Message(conversation_id=conversation.id, role="user", content=result.question))
    reply = Message(
        conversation_id=conversation.id,
        role="assistant",
        content=result.answer,
        status=result.status.value,
        citations=[c.model_dump(mode="json") for c in citations],
        details={
            "search_query": result.search_query,
            "warnings": result.warnings,
            "retrieved_count": len(result.retrieved),
            "latency_ms": result.latency_ms,
            "cost_usd": round(result.cost_usd, 6),
        },
    )
    session.add(reply)
    conversation_id = conversation.id
    await _record_usage(session, guest_id, usage_log)
    await session.refresh(reply)

    return ChatResponse(
        status=result.status,
        answer=result.answer,
        citations=citations,
        search_query=result.search_query,
        warnings=result.warnings,
        retrieved_count=len(result.retrieved),
        latency_ms=result.latency_ms,
        cost_usd=round(result.cost_usd, 6),
        conversation_id=conversation_id,
        message_id=reply.id,
        created_at=reply.created_at,
    )


async def _record_usage(
    session: AsyncSession, guest_id: uuid.UUID, usage_log: list[tuple[str, Usage]]
) -> None:
    """Record every model call, plus exactly one "chat" event per question for quotas.

    The first record_usage commit also commits any pending conversation messages.
    """
    generation = [usage for operation, usage in usage_log if operation == "chat"]
    for operation, usage in usage_log:
        if operation != "chat":
            await record_usage(session, guest_id, operation, usage)
    await record_usage(session, guest_id, "chat", generation[0] if generation else None)


async def _record_failed(
    session: AsyncSession, guest_id: uuid.UUID, usage_log: list[tuple[str, Usage]]
) -> None:
    """A failed request saves no messages, but its spend still counts towards limits."""
    await session.rollback()
    await _record_usage(session, guest_id, usage_log)
