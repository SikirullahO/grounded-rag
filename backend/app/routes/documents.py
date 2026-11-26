import hashlib
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import visible_to
from app.auth import current_guest
from app.config import Settings, get_settings
from app.db import get_session
from app.deps import get_rate_limiter
from app.errors import AppError, Conflict, Forbidden, NotFound, QuotaExceeded
from app.guardrails.rate_limit import RateLimiter
from app.guardrails.uploads import UploadRejected, validate_upload
from app.models import Document, DocumentBlob, DocumentStatus, Guest
from app.usage import ensure_guest_quota, record_usage

router = APIRouter(prefix="/documents", tags=["documents"])


class DocumentOut(BaseModel):
    id: uuid.UUID
    filename: str
    title: str | None
    file_type: str
    size_bytes: int
    status: DocumentStatus
    error: str | None
    page_count: int | None
    chunk_count: int | None
    shared: bool
    created_at: datetime
    pii_redactions: dict[str, int] = {}
    withheld_chunks: int = 0
    already_uploaded: bool = False

    @classmethod
    def of(cls, document: Document, already_uploaded: bool = False) -> "DocumentOut":
        return cls(
            id=document.id,
            filename=document.filename,
            title=document.title,
            file_type=document.file_type,
            size_bytes=document.size_bytes,
            status=document.status,
            error=document.error,
            page_count=document.page_count,
            chunk_count=document.chunk_count,
            shared=document.owner_id is None,
            created_at=document.created_at,
            pii_redactions=document.pii_redactions or {},
            withheld_chunks=document.withheld_chunks or 0,
            already_uploaded=already_uploaded,
        )


class UnsupportedUpload(AppError):
    status_code = status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
    code = "unsupported_upload"


async def get_visible_document(
    session: AsyncSession, guest: Guest, document_id: uuid.UUID
) -> Document:
    document = await session.scalar(
        select(Document).where(Document.id == document_id, visible_to(guest.id))
    )
    if document is None:
        raise NotFound("Document not found.")
    return document


@router.get("", response_model=list[DocumentOut])
async def list_documents(
    guest: Guest = Depends(current_guest), session: AsyncSession = Depends(get_session)
) -> list[DocumentOut]:
    documents = await session.scalars(
        select(Document)
        .where(visible_to(guest.id))
        .order_by(Document.owner_id.is_(None), Document.created_at.desc())
    )
    return [DocumentOut.of(document) for document in documents]


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(
    document_id: uuid.UUID,
    guest: Guest = Depends(current_guest),
    session: AsyncSession = Depends(get_session),
) -> DocumentOut:
    return DocumentOut.of(await get_visible_document(session, guest, document_id))


@router.post("", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    guest: Guest = Depends(current_guest),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> DocumentOut:
    limiter.hit(f"upload:{guest.id}", settings.rate_limit_per_minute, 60)
    data = await file.read(settings.max_upload_bytes + 1)
    try:
        upload = validate_upload(file.filename, data, settings.max_upload_bytes)
    except UploadRejected as exc:
        raise UnsupportedUpload(str(exc)) from exc

    digest = hashlib.sha256(data).hexdigest()
    existing = await session.scalar(
        select(Document).where(Document.owner_id == guest.id, Document.sha256 == digest)
    )
    if existing is not None:
        # Same content uploaded again: reuse the document instead of duplicating its chunks.
        response.status_code = status.HTTP_200_OK
        if existing.status == DocumentStatus.FAILED:
            await _store_original(session, existing.id, data)
            _queue_for_processing(existing)
            await session.commit()
            request.app.state.worker.wake()
        return DocumentOut.of(existing, already_uploaded=True)

    await ensure_guest_quota(session, guest.id, "upload", settings.daily_uploads_per_guest)
    owned = await session.scalar(
        select(func.count()).select_from(Document).where(Document.owner_id == guest.id)
    )
    if owned >= settings.max_documents_per_guest:
        raise QuotaExceeded(
            f"You can keep up to {settings.max_documents_per_guest} documents. "
            "Delete one to upload another."
        )

    document = Document(
        id=uuid.uuid4(),
        owner_id=guest.id,
        filename=upload.filename,
        file_type=upload.file_type,
        size_bytes=len(data),
        sha256=digest,
        status=DocumentStatus.PENDING,
    )
    session.add(document)
    await session.flush()
    session.add(DocumentBlob(document_id=document.id, content=data))
    await record_usage(session, guest.id, "upload", None)
    await session.refresh(document)

    request.app.state.worker.wake()
    return DocumentOut.of(document)


@router.post("/{document_id}/reprocess", response_model=DocumentOut)
async def reprocess_document(
    request: Request,
    document_id: uuid.UUID,
    guest: Guest = Depends(current_guest),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> DocumentOut:
    """Re-run ingestion from the stored original, e.g. after a failure."""
    limiter.hit(f"upload:{guest.id}", settings.rate_limit_per_minute, 60)
    document = await get_visible_document(session, guest, document_id)
    if document.owner_id is None:
        raise Forbidden("Shared demo documents cannot be reprocessed.")
    if document.status in (DocumentStatus.PENDING, DocumentStatus.PROCESSING):
        raise Conflict("This document is already being processed.")
    if await session.get(DocumentBlob, document.id) is None:
        raise Conflict("The original file is no longer stored. Please upload it again.")
    _queue_for_processing(document)
    await session.commit()
    request.app.state.worker.wake()
    return DocumentOut.of(document)


def _queue_for_processing(document: Document) -> None:
    document.status = DocumentStatus.PENDING
    document.error = None
    document.attempts = 0
    document.processing_started_at = None


async def _store_original(session: AsyncSession, document_id: uuid.UUID, data: bytes) -> None:
    blob = await session.get(DocumentBlob, document_id)
    if blob is None:
        session.add(DocumentBlob(document_id=document_id, content=data))
    else:
        blob.content = data


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: uuid.UUID,
    guest: Guest = Depends(current_guest),
    session: AsyncSession = Depends(get_session),
) -> None:
    document = await get_visible_document(session, guest, document_id)
    if document.owner_id is None:
        raise Forbidden("Shared demo documents cannot be deleted.")
    await session.delete(document)
    await session.commit()
