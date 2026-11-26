import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.models import Chunk, Document, DocumentStatus, Guest
from app.retrieval.search import RetrievalMode, reciprocal_rank_fusion, search
from tests.fakes import fake_embedding

pytestmark = pytest.mark.db


async def make_guest(db) -> uuid.UUID:
    guest = Guest(id=uuid.uuid4(), expires_at=datetime.now(UTC) + timedelta(days=1))
    db.add(guest)
    await db.commit()
    return guest.id


async def add_document(db, owner_id, filename, passages, status=DocumentStatus.READY) -> uuid.UUID:
    document = Document(
        id=uuid.uuid4(),
        owner_id=owner_id,
        filename=filename,
        file_type="md",
        size_bytes=1,
        sha256=hashlib.sha256(filename.encode()).hexdigest(),
        status=status,
        title=filename,
    )
    db.add(document)
    await db.flush()
    for index, passage in enumerate(passages):
        db.add(
            Chunk(
                document_id=document.id,
                chunk_index=index,
                page=index + 1,
                heading=None,
                text=passage,
                token_count=len(passage.split()),
                content_hash=hashlib.sha256(passage.encode()).hexdigest(),
                embedding=fake_embedding(passage),
            )
        )
    await db.commit()
    return document.id


async def run(db, guest_id, query, mode=RetrievalMode.HYBRID, top_k=3, document_ids=None):
    return await search(
        db,
        guest_id=guest_id,
        query_text=query,
        query_embedding=fake_embedding(query),
        mode=mode,
        top_k=top_k,
        candidates=10,
        rrf_k=60,
        document_ids=document_ids,
    )


PASSAGES = [
    "A CronJob creates Jobs on a repeating schedule using cron syntax.",
    "The Horizontal Pod Autoscaler scales replicas based on CPU utilization.",
    "A StatefulSet gives each Pod a stable network identity and persistent storage.",
]


def test_reciprocal_rank_fusion_rewards_agreement() -> None:
    fused = reciprocal_rank_fusion({"dense": [1, 2, 3], "keyword": [2, 4]}, k=60)
    assert [chunk_id for chunk_id, _ in fused] == [2, 1, 4, 3]
    assert fused[0][1] == pytest.approx(1 / 62 + 1 / 61)


@pytest.mark.parametrize("mode", list(RetrievalMode))
async def test_each_mode_finds_the_relevant_passage(db, mode) -> None:
    guest = await make_guest(db)
    await add_document(db, guest, "k8s.md", PASSAGES)
    results = await run(db, guest, "How does the autoscaler scale replicas?", mode=mode)
    assert results[0].text == PASSAGES[1]
    assert results[0].page == 2
    assert results[0].filename == "k8s.md"


async def test_hybrid_reports_similarity_and_component_ranks(db) -> None:
    guest = await make_guest(db)
    await add_document(db, guest, "k8s.md", PASSAGES)
    top = (await run(db, guest, "stable network identity for StatefulSet pods"))[0]
    assert top.text == PASSAGES[2]
    assert top.ranks == {"dense": 1, "keyword": 1}
    assert 0 < top.similarity <= 1


async def test_keyword_search_handles_punctuation_and_stopword_queries(db) -> None:
    guest = await make_guest(db)
    await add_document(db, guest, "k8s.md", PASSAGES)
    assert await run(db, guest, "the of and", mode=RetrievalMode.KEYWORD) == []
    results = await run(db, guest, "cron's schedule?! (it) & | !", mode=RetrievalMode.KEYWORD)
    assert results[0].text == PASSAGES[0]


async def test_retrieval_never_returns_another_guests_documents(db) -> None:
    alice, bob = await make_guest(db), await make_guest(db)
    await add_document(db, alice, "alice-secret.md", ["Alice's salary is 90000 dollars."])
    await add_document(db, bob, "bob.md", ["Bob likes Kubernetes."])
    for mode in RetrievalMode:
        results = await run(db, bob, "What is Alice's salary in dollars?", mode=mode, top_k=10)
        assert all(r.filename == "bob.md" for r in results)


async def test_shared_documents_are_searchable_by_everyone(db) -> None:
    guest = await make_guest(db)
    await add_document(db, None, "shared.md", PASSAGES)
    results = await run(db, guest, "CronJob schedule")
    assert results[0].filename == "shared.md"


async def test_unfinished_documents_are_not_searchable(db) -> None:
    guest = await make_guest(db)
    for status in (DocumentStatus.PENDING, DocumentStatus.PROCESSING, DocumentStatus.FAILED):
        await add_document(db, guest, f"{status}.md", PASSAGES, status=status)
    assert await run(db, guest, "CronJob schedule") == []


async def test_search_can_be_restricted_to_selected_documents(db) -> None:
    guest = await make_guest(db)
    first = await add_document(db, guest, "first.md", [PASSAGES[0]])
    await add_document(db, guest, "second.md", [PASSAGES[0] + " Duplicate."])
    results = await run(db, guest, "CronJob schedule", document_ids=[first], top_k=5)
    assert {r.filename for r in results} == {"first.md"}


async def test_top_k_limits_results(db) -> None:
    guest = await make_guest(db)
    await add_document(db, guest, "many.md", [f"Pods pod number {i}" for i in range(10)])
    assert len(await run(db, guest, "pods", top_k=4)) == 4
