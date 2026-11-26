import asyncio
import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.errors import ServiceUnavailable
from app.ingestion.chunking import TextChunk, chunk_sections
from app.ingestion.parsers import DocumentParseError, ParsedDocument, parse_document
from app.llm.client import LLMError, OpenAIService
from app.models import Chunk, Document, DocumentBlob, DocumentStatus
from app.usage import ensure_budget_available, record_usage

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3


class IngestionFailed(Exception):
    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable


def embedding_input(title: str | None, chunk: TextChunk) -> str:
    """Prefix each chunk with its document title and section heading before embedding."""
    header = [part for part in (title, chunk.heading) if part]
    header_text = " > ".join(dict.fromkeys(header))
    return f"{header_text}\n\n{chunk.text}" if header_text else chunk.text


def _parse_and_chunk(
    data: bytes, file_type: str, settings: Settings
) -> tuple[ParsedDocument, list[TextChunk]]:
    parsed = parse_document(data, file_type, settings.max_pages_per_document)
    chunks = chunk_sections(
        parsed.sections, settings.chunk_size_tokens, settings.chunk_overlap_tokens
    )
    return parsed, chunks


async def ingest_document(
    session: AsyncSession, document: Document, llm: OpenAIService, settings: Settings
) -> None:
    blob = await session.get(DocumentBlob, document.id)
    if blob is None:
        raise IngestionFailed("The uploaded file is no longer available. Please upload it again.")

    try:
        parsed, chunks = await asyncio.to_thread(
            _parse_and_chunk, blob.content, document.file_type, settings
        )
    except DocumentParseError as exc:
        raise IngestionFailed(str(exc)) from exc

    if not chunks:
        raise IngestionFailed("No readable text was found in the document.")
    if len(chunks) > settings.max_chunks_per_document:
        raise IngestionFailed(
            f"The document is too long ({len(chunks)} passages; "
            f"the limit is {settings.max_chunks_per_document})."
        )

    title = parsed.title or document.filename
    try:
        await ensure_budget_available(session, settings)
        vectors, usage = await llm.embed([embedding_input(title, chunk) for chunk in chunks])
    except ServiceUnavailable as exc:
        raise IngestionFailed(exc.message) from exc
    except LLMError as exc:
        raise IngestionFailed(exc.user_message, retryable=exc.retryable) from exc
    await record_usage(session, document.owner_id, "embed", usage)

    await session.execute(delete(Chunk).where(Chunk.document_id == document.id))
    session.add_all(
        Chunk(
            document_id=document.id,
            chunk_index=chunk.index,
            page=chunk.page,
            heading=chunk.heading,
            text=chunk.text,
            token_count=chunk.token_count,
            content_hash=chunk.content_hash,
            embedding=vector,
        )
        for chunk, vector in zip(chunks, vectors, strict=True)
    )
    document.title = title[:500]
    document.page_count = parsed.page_count
    document.chunk_count = len(chunks)
    document.status = DocumentStatus.READY
    document.error = None
    await session.delete(blob)
    await session.commit()


async def process_document(
    session: AsyncSession, document_id: uuid.UUID, llm: OpenAIService, settings: Settings
) -> DocumentStatus:
    document = await session.get(Document, document_id)
    if document is None:
        return DocumentStatus.FAILED

    try:
        await ingest_document(session, document, llm, settings)
        logger.info("Ingested document %s (%s chunks)", document.id, document.chunk_count)
        return DocumentStatus.READY
    except IngestionFailed as exc:
        await session.rollback()
        return await _mark_failure(session, document_id, exc.message, exc.retryable)
    except Exception:
        logger.exception("Unexpected ingestion failure for document %s", document_id)
        await session.rollback()
        return await _mark_failure(
            session, document_id, "Processing failed unexpectedly.", retryable=False
        )


async def _mark_failure(
    session: AsyncSession, document_id: uuid.UUID, message: str, retryable: bool
) -> DocumentStatus:
    document = await session.get(Document, document_id)
    if document is None:
        return DocumentStatus.FAILED
    if retryable and document.attempts < MAX_ATTEMPTS:
        document.status = DocumentStatus.PENDING
        document.error = message
    else:
        document.status = DocumentStatus.FAILED
        document.error = message[:500]
        await session.execute(delete(DocumentBlob).where(DocumentBlob.document_id == document_id))
    document.updated_at = datetime.now(UTC)
    await session.commit()
    logger.info("Document %s ingestion %s: %s", document_id, document.status.value, message)
    return document.status
