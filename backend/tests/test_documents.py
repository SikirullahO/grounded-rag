import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text, update

from app.config import get_settings
from app.ingestion.worker import purge_expired_guests
from app.llm.client import LLMError, Usage
from app.models import Chunk, Document, DocumentBlob, DocumentStatus, Guest, UsageEvent
from app.usage import record_usage
from tests.factories import make_pdf

pytestmark = pytest.mark.db

GUIDE = (
    "# CronJobs\n\nA CronJob creates Jobs on a repeating schedule written in cron format.\n\n"
    "## Concurrency\n\nThe concurrencyPolicy field controls overlapping runs: Allow, Forbid "
    "or Replace.\n"
)


async def upload(client, name="guide.md", data: bytes | None = None, content_type="text/markdown"):
    data = GUIDE.encode() if data is None else data
    return await client.post("/api/documents", files={"file": (name, data, content_type)})


async def new_guest_client(app) -> AsyncClient:
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    app.state.rate_limiter.reset()
    assert (await client.post("/api/session")).status_code == 200
    return client


async def test_upload_is_queued_then_ingested(app, guest_client, db) -> None:
    response = await upload(guest_client)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "pending" and body["shared"] is False

    assert await app.state.worker.process_available() == 1

    document = (await guest_client.get(f"/api/documents/{body['id']}")).json()
    assert document["status"] == "ready"
    assert document["title"] == "CronJobs"
    assert document["chunk_count"] >= 1

    chunks = (
        await db.scalars(select(Chunk).where(Chunk.document_id == uuid.UUID(body["id"])))
    ).all()
    assert chunks and all(len(c.embedding) == 1536 for c in chunks)
    assert chunks[0].heading == "CronJobs"
    assert await db.get(DocumentBlob, uuid.UUID(body["id"])) is None

    operations = (await db.scalars(select(UsageEvent.operation))).all()
    assert sorted(operations) == ["embed", "upload"]


async def test_pdf_chunks_keep_page_numbers(app, guest_client, db) -> None:
    data = make_pdf(["Pods are the smallest unit.", "Services expose Pods."])
    response = await upload(guest_client, "k8s.pdf", data, "application/pdf")
    await app.state.worker.process_available()
    pages = (
        await db.scalars(
            select(Chunk.page)
            .where(Chunk.document_id == uuid.UUID(response.json()["id"]))
            .order_by(Chunk.chunk_index)
        )
    ).all()
    assert pages == [1, 2]


async def test_unsupported_and_mismatched_uploads_are_rejected(guest_client) -> None:
    response = await upload(guest_client, "tool.exe", b"MZ", "application/octet-stream")
    assert response.status_code == 415
    assert "Unsupported file type" in response.json()["error"]["message"]

    response = await upload(guest_client, "fake.pdf", b"not a pdf", "application/pdf")
    assert response.status_code == 415


async def test_oversized_upload_is_rejected_before_reading(guest_client) -> None:
    limit = get_settings().max_upload_bytes
    response = await upload(guest_client, "big.txt", b"a" * (limit + 128 * 1024), "text/plain")
    assert response.status_code == 413


async def test_duplicate_upload_is_rejected(guest_client) -> None:
    assert (await upload(guest_client)).status_code == 201
    response = await upload(guest_client, "copy.md")
    assert response.status_code == 422
    assert "already uploaded" in response.json()["error"]["message"]


async def test_document_count_limit(guest_client, settings, monkeypatch) -> None:
    monkeypatch.setattr(settings, "max_documents_per_guest", 1)
    assert (await upload(guest_client)).status_code == 201
    response = await upload(guest_client, "other.md", b"# Other\n\ntext")
    assert response.status_code == 429


async def test_guests_cannot_see_or_delete_each_others_documents(app, guest_client) -> None:
    document_id = (await upload(guest_client)).json()["id"]
    other = await new_guest_client(app)
    try:
        assert (await other.get("/api/documents")).json() == []
        assert (await other.get(f"/api/documents/{document_id}")).status_code == 404
        assert (await other.delete(f"/api/documents/{document_id}")).status_code == 404
    finally:
        await other.aclose()
    assert (await guest_client.get(f"/api/documents/{document_id}")).status_code == 200


async def test_shared_documents_are_visible_but_not_deletable(guest_client, db) -> None:
    shared = Document(
        id=uuid.uuid4(),
        owner_id=None,
        filename="demo.md",
        file_type="md",
        size_bytes=10,
        sha256="0" * 64,
        status=DocumentStatus.READY,
    )
    db.add(shared)
    await db.commit()

    listed = (await guest_client.get("/api/documents")).json()
    assert [d["shared"] for d in listed] == [True]
    response = await guest_client.delete(f"/api/documents/{shared.id}")
    assert response.status_code == 403


async def test_delete_removes_chunks(app, guest_client, db) -> None:
    document_id = (await upload(guest_client)).json()["id"]
    await app.state.worker.process_available()
    assert (await guest_client.delete(f"/api/documents/{document_id}")).status_code == 204
    assert await db.scalar(select(func.count()).select_from(Chunk)) == 0


async def test_unparseable_document_fails_with_reason(app, guest_client, db) -> None:
    data = make_pdf([""])
    document_id = (await upload(guest_client, "scan.pdf", data, "application/pdf")).json()["id"]
    await app.state.worker.process_available()
    document = (await guest_client.get(f"/api/documents/{document_id}")).json()
    assert document["status"] == "failed"
    assert "Scanned" in document["error"]
    assert await db.get(DocumentBlob, uuid.UUID(document_id)) is None


async def test_transient_embedding_failure_is_retried_then_fails(
    app, guest_client, fake_llm
) -> None:
    fake_llm.embed_error = LLMError("Temporarily unavailable.", retryable=True)
    document_id = (await upload(guest_client)).json()["id"]

    for expected in ["pending", "pending", "failed"]:
        await app.state.worker.process_available()
        document = (await guest_client.get(f"/api/documents/{document_id}")).json()
        assert document["status"] == expected
    assert document["error"] == "Temporarily unavailable."


async def test_ingestion_stops_when_budget_is_exhausted(app, guest_client, db, fake_llm) -> None:
    await record_usage(db, None, "chat", Usage("m", 0, 0, get_settings().daily_budget_usd))
    document_id = (await upload(guest_client)).json()["id"]
    await app.state.worker.process_available()
    document = (await guest_client.get(f"/api/documents/{document_id}")).json()
    assert document["status"] == "failed"
    assert "budget" in document["error"]
    assert not [call for call in fake_llm.calls if call[0] == "embed"]


async def test_stale_processing_job_is_reclaimed(app, guest_client, db) -> None:
    document_id = uuid.UUID((await upload(guest_client)).json()["id"])
    await db.execute(
        update(Document)
        .where(Document.id == document_id)
        .values(
            status=DocumentStatus.PROCESSING,
            processing_started_at=text("now() - interval '1 hour'"),
        )
    )
    await db.commit()
    assert await app.state.worker.process_available() == 1
    await db.refresh(await db.get(Document, document_id))
    assert (await db.get(Document, document_id)).status == DocumentStatus.READY


async def test_expired_guest_workspaces_are_purged(app, guest_client, db) -> None:
    await upload(guest_client)
    await app.state.worker.process_available()
    await db.execute(update(Guest).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    await db.commit()
    assert await purge_expired_guests(db) == 1
    assert await db.scalar(select(func.count()).select_from(Document)) == 0
    assert await db.scalar(select(func.count()).select_from(Chunk)) == 0
