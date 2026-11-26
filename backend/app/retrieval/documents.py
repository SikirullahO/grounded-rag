"""Retrieval for questions about a whole document ("summarise the uploaded document").

Similarity search cannot answer these: the query "summarise the document" is not similar to
any passage. Instead the target document is resolved from the question and the conversation,
and its passages are read in order.
"""

import re
import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import visible_to
from app.models import Chunk, Document, DocumentStatus
from app.retrieval.search import RetrievedChunk

_OVERVIEW = re.compile(
    r"\b(summari[sz]e|summary|overview|tl;?dr|gist|outline"
    r"|main (points?|ideas?|takeaways?|topics?|themes?)|key (points?|takeaways?|ideas?)"
    r"|what(?:'s| is| are) (?:this|that|the|my|these) "
    r"(?:document|file|doc|upload|pdf)s?\b.*\babout)\b",
    re.IGNORECASE,
)
_REFERS_TO_UPLOAD = re.compile(
    r"\b(uploaded|my|this|that|the) (document|file|doc|upload|pdf|report|notes?)\b", re.IGNORECASE
)
_WORD = re.compile(r"[a-z0-9]{3,}")
_STOP = {"the", "and", "for", "with", "this", "that", "document", "file", "doc", "pdf", "notes"}


def is_overview_request(question: str) -> bool:
    return bool(_OVERVIEW.search(question))


def _name_tokens(document: Document) -> set[str]:
    names = f"{document.title or ''} {document.filename.rsplit('.', 1)[0]}".lower()
    return {w for w in _WORD.findall(names.replace("-", " ").replace("_", " ")) if w not in _STOP}


async def resolve_target_document(
    session: AsyncSession,
    guest_id: uuid.UUID,
    question: str,
    focus_document_ids: Sequence[uuid.UUID],
) -> Document | None:
    """Pick the document a whole-document question refers to, or None if unclear."""
    documents = list(
        await session.scalars(
            select(Document)
            .where(visible_to(guest_id), Document.status == DocumentStatus.READY)
            .order_by(Document.created_at.desc())
        )
    )
    words = set(_WORD.findall(question.lower()))
    named = [d for d in documents if (tokens := _name_tokens(d)) and tokens <= words]
    if len(named) == 1:
        return named[0]

    focused = [d for d in documents if d.id in set(focus_document_ids)]
    if len(focused) == 1:
        return focused[0]

    own = [d for d in documents if d.owner_id == guest_id]
    if own and _REFERS_TO_UPLOAD.search(question):
        return own[0]
    return None


async def document_passages(
    session: AsyncSession, guest_id: uuid.UUID, document: Document, limit: int
) -> list[RetrievedChunk]:
    """The document's first passages in reading order, as retrieval results."""
    rows = await session.execute(
        select(Chunk)
        .join(Document, Chunk.document_id == Document.id)
        .where(
            Chunk.document_id == document.id,
            Chunk.withheld.is_(False),
            visible_to(guest_id),
            Document.status == DocumentStatus.READY,
        )
        .order_by(Chunk.chunk_index)
        .limit(limit)
    )
    return [
        RetrievedChunk(
            chunk_id=chunk.id,
            document_id=document.id,
            filename=document.filename,
            title=document.title,
            page=chunk.page,
            heading=chunk.heading,
            text=chunk.text,
            similarity=1.0,
            fused_score=1.0,
            ranks={"document": position},
        )
        for position, chunk in enumerate(rows.scalars(), start=1)
    ]
