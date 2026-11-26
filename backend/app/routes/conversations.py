import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_guest
from app.conversations import get_owned_conversation, load_messages
from app.db import get_session
from app.errors import NotFound
from app.models import Conversation, Guest, Message

router = APIRouter(prefix="/conversations", tags=["conversations"])

LIST_LIMIT = 100


class ConversationSummary(BaseModel):
    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime
    message_count: int


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    status: str | None
    citations: list[dict]
    details: dict
    created_at: datetime


class ConversationDetail(BaseModel):
    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime
    messages: list[MessageOut]


@router.get("", response_model=list[ConversationSummary])
async def list_conversations(
    guest: Guest = Depends(current_guest), session: AsyncSession = Depends(get_session)
) -> list[ConversationSummary]:
    counts = (
        select(Message.conversation_id, func.count().label("n"))
        .group_by(Message.conversation_id)
        .subquery()
    )
    rows = await session.execute(
        select(Conversation, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.conversation_id == Conversation.id)
        .where(Conversation.guest_id == guest.id)
        .order_by(Conversation.updated_at.desc())
        .limit(LIST_LIMIT)
    )
    return [
        ConversationSummary(
            id=c.id,
            title=c.title,
            created_at=c.created_at,
            updated_at=c.updated_at,
            message_count=n,
        )
        for c, n in rows
    ]


async def _owned(session: AsyncSession, guest: Guest, conversation_id: uuid.UUID) -> Conversation:
    conversation = await get_owned_conversation(session, guest.id, conversation_id)
    if conversation is None:
        raise NotFound("Conversation not found.")
    return conversation


@router.get("/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: uuid.UUID,
    guest: Guest = Depends(current_guest),
    session: AsyncSession = Depends(get_session),
) -> ConversationDetail:
    conversation = await _owned(session, guest, conversation_id)
    messages = await load_messages(session, conversation.id)
    return ConversationDetail(
        id=conversation.id,
        title=conversation.title,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        messages=[
            MessageOut(
                id=m.id,
                role=m.role,
                content=m.content,
                status=m.status,
                citations=m.citations or [],
                details=m.details or {},
                created_at=m.created_at,
            )
            for m in messages
        ],
    )


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: uuid.UUID,
    guest: Guest = Depends(current_guest),
    session: AsyncSession = Depends(get_session),
) -> None:
    await session.delete(await _owned(session, guest, conversation_id))
    await session.commit()
