import hashlib
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.guardrails.uploads import validate_upload
from app.ingestion.worker import IngestionWorker
from app.llm.client import OpenAIService
from app.models import Document, DocumentBlob, DocumentStatus


async def ingest_shared_documents(
    sessionmaker: async_sessionmaker[AsyncSession],
    llm: OpenAIService,
    settings: Settings,
    paths: list[Path],
) -> list[Document]:
    """Add files to the shared (read-only) corpus, re-ingesting any whose content changed."""
    async with sessionmaker() as session:
        for path in paths:
            data = path.read_bytes()
            upload = validate_upload(path.name, data, max_bytes=50 * 1024 * 1024)
            digest = hashlib.sha256(data).hexdigest()
            existing = await session.scalar(
                select(Document).where(
                    Document.owner_id.is_(None), Document.filename == upload.filename
                )
            )
            if existing and existing.sha256 == digest and existing.status == DocumentStatus.READY:
                continue
            if existing:
                await session.delete(existing)
                await session.flush()
            document = Document(
                id=uuid.uuid4(),
                owner_id=None,
                filename=upload.filename,
                file_type=upload.file_type,
                size_bytes=len(data),
                sha256=digest,
                status=DocumentStatus.PENDING,
            )
            session.add(document)
            await session.flush()
            session.add(DocumentBlob(document_id=document.id, content=data))
        await session.commit()

    worker = IngestionWorker(sessionmaker, llm, settings)
    for _ in range(5):
        if not await worker.process_available():
            break

    async with sessionmaker() as session:
        return list(await session.scalars(select(Document).where(Document.owner_id.is_(None))))
