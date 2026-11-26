import asyncio
import contextlib
import logging
import time
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.ingestion.pipeline import process_document
from app.llm.client import OpenAIService
from app.models import DocumentStatus, Guest

logger = logging.getLogger(__name__)

STALE_AFTER_SECONDS = 600
CLEANUP_INTERVAL_SECONDS = 3600

_CLAIM_SQL = text(
    """
    UPDATE documents SET status = 'processing', processing_started_at = now(),
                         attempts = attempts + 1, updated_at = now()
    WHERE id = (
        SELECT id FROM documents
        WHERE status = 'pending'
           OR (status = 'processing'
               AND processing_started_at < now() - make_interval(secs => :stale))
        ORDER BY created_at
        FOR UPDATE SKIP LOCKED
        LIMIT 1
    )
    RETURNING id
    """
)


async def claim_next_document(session: AsyncSession) -> uuid.UUID | None:
    document_id = await session.scalar(_CLAIM_SQL, {"stale": float(STALE_AFTER_SECONDS)})
    await session.commit()
    return document_id


async def purge_expired_guests(session: AsyncSession) -> int:
    result = await session.execute(delete(Guest).where(Guest.expires_at <= datetime.now(UTC)))
    await session.commit()
    return result.rowcount or 0


class IngestionWorker:
    """Processes queued uploads inside the API process, one document at a time."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        llm: OpenAIService,
        settings: Settings,
        poll_interval: float = 10.0,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._llm = llm
        self._settings = settings
        self._poll_interval = poll_interval
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._last_cleanup = 0.0

    def wake(self) -> None:
        self._wake.set()

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="ingestion-worker")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def process_available(self) -> int:
        """Process queued documents until none remain; returns how many were handled."""
        handled = 0
        while True:
            async with self._sessionmaker() as session:
                document_id = await claim_next_document(session)
                if document_id is None:
                    return handled
                status = await process_document(session, document_id, self._llm, self._settings)
            handled += 1
            if status == DocumentStatus.PENDING:
                return handled

    async def _run(self) -> None:
        while True:
            try:
                await self._maybe_cleanup()
                await self.process_available()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Ingestion worker iteration failed")
            self._wake.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=self._poll_interval)

    async def _maybe_cleanup(self) -> None:
        now = time.monotonic()
        if now - self._last_cleanup < CLEANUP_INTERVAL_SECONDS:
            return
        self._last_cleanup = now
        async with self._sessionmaker() as session:
            removed = await purge_expired_guests(session)
        if removed:
            logger.info("Removed %s expired guest workspaces", removed)
