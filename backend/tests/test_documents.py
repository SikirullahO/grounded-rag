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
    blob = await db.get(DocumentBlob, uuid.UUID(body["id"]))
    assert blob.content == GUIDE.encode()
    assert "concurrencyPolicy" in blob.extracted_text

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


async def test_reuploading_identical_content_returns_the_existing_document(app, guest_client, db):
    first = await upload(guest_client)
    assert first.status_code == 201
    await app.state.worker.process_available()
    again = await upload(guest_client, "copy.md")
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["already_uploaded"] is True
    assert await db.scalar(select(func.count()).select_from(Document)) == 1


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
    assert await db.get(DocumentBlob, uuid.UUID(document_id)) is not None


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


CARD_DOC = (
    b"# Billing runbook\n\n"
    b"The test card is 4111 1111 1111 1111 and support is billing@example.com.\n"
)


async def test_high_risk_pii_is_redacted_before_storage_and_embedding(app, guest_client, db):
    document_id = (await upload(guest_client, "billing.md", CARD_DOC)).json()["id"]
    await app.state.worker.process_available()
    body = (await guest_client.get(f"/api/documents/{document_id}")).json()
    assert body["status"] == "ready"
    assert body["pii_redactions"] == {"payment_card": 1}

    chunk_text = " ".join((await db.scalars(select(Chunk.text))).all())
    assert "4111" not in chunk_text and "[REDACTED CARD NUMBER]" in chunk_text
    assert "billing@example.com" in chunk_text
    blob = await db.get(DocumentBlob, uuid.UUID(document_id))
    assert "4111" not in blob.extracted_text
    assert b"4111 1111 1111 1111" in blob.content


async def test_contact_details_are_redacted_when_configured(
    app, guest_client, db, settings, monkeypatch
):
    monkeypatch.setattr(settings, "redact_contact_details", True)
    await upload(guest_client, "billing.md", CARD_DOC)
    await app.state.worker.process_available()
    chunk_text = " ".join((await db.scalars(select(Chunk.text))).all())
    assert "billing@example.com" not in chunk_text and "[REDACTED EMAIL]" in chunk_text


async def test_unsafe_passages_are_withheld_from_retrieval(app, guest_client, db, fake_llm):
    fake_llm.moderation_rules = {"detonator wiring": {"illicit", "illicit/violent"}}
    data = b"# Notes\n\nSafe intro about Pods.\n\n" + b"word " * 600 + b"\n\ndetonator wiring steps"
    document_id = (await upload(guest_client, "notes.md", data)).json()["id"]
    await app.state.worker.process_available()
    body = (await guest_client.get(f"/api/documents/{document_id}")).json()
    assert body["status"] == "ready" and body["withheld_chunks"] == 1

    from app.retrieval.search import RetrievalMode, search
    from tests.fakes import fake_embedding

    guest_id = (await db.get(Document, uuid.UUID(document_id))).owner_id
    results = await search(
        db,
        guest_id=guest_id,
        query_text="detonator wiring",
        query_embedding=fake_embedding("detonator wiring"),
        mode=RetrievalMode.HYBRID,
        top_k=10,
        candidates=20,
        rrf_k=60,
    )
    assert results and all("detonator" not in r.text for r in results)


async def test_moderation_outage_fails_closed_and_document_can_be_reprocessed(
    app, guest_client, fake_llm, db
):
    fake_llm.moderation_error = LLMError("Temporarily unavailable.", retryable=True)
    document_id = (await upload(guest_client)).json()["id"]
    for _ in range(3):
        await app.state.worker.process_available()
    failed = (await guest_client.get(f"/api/documents/{document_id}")).json()
    assert failed["status"] == "failed"
    assert not [c for c in fake_llm.calls if c[0] == "embed"]

    fake_llm.moderation_error = None
    response = await guest_client.post(f"/api/documents/{document_id}/reprocess")
    assert response.status_code == 200 and response.json()["status"] == "pending"
    await app.state.worker.process_available()
    assert (await guest_client.get(f"/api/documents/{document_id}")).json()["status"] == "ready"


async def test_reprocessing_replaces_chunks_without_duplicates(app, guest_client, db):
    document_id = (await upload(guest_client)).json()["id"]
    await app.state.worker.process_available()
    before = await db.scalar(select(func.count()).select_from(Chunk))
    assert (await guest_client.post(f"/api/documents/{document_id}/reprocess")).status_code == 200
    await app.state.worker.process_available()
    assert await db.scalar(select(func.count()).select_from(Chunk)) == before


async def test_reupload_of_failed_document_retries_the_same_record(app, guest_client, db):
    first = (await upload(guest_client, "scan.pdf", make_pdf([""]), "application/pdf")).json()
    await app.state.worker.process_available()
    again = await upload(guest_client, "scan.pdf", make_pdf([""]), "application/pdf")
    assert again.status_code == 200 and again.json()["id"] == first["id"]
    assert again.json()["status"] == "pending"
    assert await db.scalar(select(func.count()).select_from(Document)) == 1


async def test_reprocess_is_restricted_to_the_owner(app, guest_client, db):
    document_id = (await upload(guest_client)).json()["id"]
    await app.state.worker.process_available()
    other = await new_guest_client(app)
    try:
        response = await other.post(f"/api/documents/{document_id}/reprocess")
        assert response.status_code == 404
    finally:
        await other.aclose()
    shared = Document(
        id=uuid.uuid4(),
        owner_id=None,
        filename="demo.md",
        file_type="md",
        size_bytes=1,
        sha256="1" * 64,
        status=DocumentStatus.READY,
    )
    db.add(shared)
    await db.commit()
    assert (await guest_client.post(f"/api/documents/{shared.id}/reprocess")).status_code == 403


async def test_reprocess_rejects_documents_already_in_progress(guest_client):
    document_id = (await upload(guest_client)).json()["id"]
    response = await guest_client.post(f"/api/documents/{document_id}/reprocess")
    assert response.status_code == 409


async def test_delete_removes_original_text_and_chunks(app, guest_client, db):
    document_id = (await upload(guest_client)).json()["id"]
    await app.state.worker.process_available()
    assert (await guest_client.delete(f"/api/documents/{document_id}")).status_code == 204
    assert await db.get(DocumentBlob, uuid.UUID(document_id)) is None
    assert await db.scalar(select(func.count()).select_from(Chunk)) == 0


async def test_documents_survive_a_new_app_instance(app, guest_client, settings, fake_llm):
    from app.db import dispose_engine
    from app.main import create_app

    document_id = (await upload(guest_client)).json()["id"]
    await app.state.worker.process_available()
    cookies = dict(guest_client.cookies)

    await dispose_engine()
    restarted = create_app(settings=settings, llm=fake_llm)
    async with AsyncClient(
        transport=ASGITransport(app=restarted), base_url="http://test", cookies=cookies
    ) as client:
        listed = (await client.get("/api/documents")).json()
    assert [(d["id"], d["status"]) for d in listed] == [(document_id, "ready")]
