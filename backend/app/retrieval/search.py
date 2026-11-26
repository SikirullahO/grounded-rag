import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from sqlalchemy import func, literal_column, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import visible_to
from app.models import Chunk, Document, DocumentStatus


class RetrievalMode(StrEnum):
    DENSE = "dense"
    KEYWORD = "keyword"
    HYBRID = "hybrid"


@dataclass
class RetrievedChunk:
    chunk_id: int
    document_id: uuid.UUID
    filename: str
    title: str | None
    page: int | None
    heading: str | None
    text: str
    similarity: float
    fused_score: float
    ranks: dict[str, int] = field(default_factory=dict)


def _search_scope(guest_id: uuid.UUID, document_ids: Sequence[uuid.UUID] | None):
    conditions = [
        Document.status == DocumentStatus.READY,
        visible_to(guest_id),
        Chunk.withheld.is_(False),
    ]
    if document_ids:
        conditions.append(Document.id.in_(document_ids))
    return conditions


async def dense_search(
    session: AsyncSession,
    embedding: list[float],
    guest_id: uuid.UUID,
    limit: int,
    document_ids: Sequence[uuid.UUID] | None = None,
) -> list[int]:
    # Iterative scans keep filtered HNSW queries from returning too few rows (pgvector >= 0.8).
    await session.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))
    await session.execute(text("SET LOCAL hnsw.ef_search = 100"))
    distance = Chunk.embedding.cosine_distance(embedding)
    rows = await session.execute(
        select(Chunk.id, distance.label("distance"))
        .join(Document, Chunk.document_id == Document.id)
        .where(*_search_scope(guest_id, document_ids))
        .order_by(distance)
        .limit(limit)
    )
    return [chunk_id for chunk_id, _ in sorted(rows.all(), key=lambda row: row.distance)]


# Normalises the question with the same English config used for indexing, then ORs the
# resulting lexemes; websearch_to_tsquery would AND them and miss most natural-language questions.
_OR_QUERY_SQL = text(
    "SELECT string_agg(quote_literal(lexeme), ' | ') "
    "FROM unnest(tsvector_to_array(to_tsvector('english', :query_text))) AS lexeme"
)
_SIMPLE = literal_column("'simple'::regconfig")


async def keyword_search(
    session: AsyncSession,
    query_text: str,
    guest_id: uuid.UUID,
    limit: int,
    document_ids: Sequence[uuid.UUID] | None = None,
) -> list[int]:
    or_query = await session.scalar(_OR_QUERY_SQL, {"query_text": query_text})
    if not or_query:
        return []
    tsquery = func.to_tsquery(_SIMPLE, or_query)
    rank = func.ts_rank_cd(Chunk.search_vector, tsquery, 32)
    rows = await session.execute(
        select(Chunk.id)
        .join(Document, Chunk.document_id == Document.id)
        .where(Chunk.search_vector.op("@@")(tsquery), *_search_scope(guest_id, document_ids))
        .order_by(rank.desc(), Chunk.id)
        .limit(limit)
    )
    return list(rows.scalars())


def reciprocal_rank_fusion(rankings: dict[str, list[int]], k: int) -> list[tuple[int, float]]:
    scores: dict[int, float] = {}
    for ranked_ids in rankings.values():
        for rank, chunk_id in enumerate(ranked_ids, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


async def search(
    session: AsyncSession,
    *,
    guest_id: uuid.UUID,
    query_text: str,
    query_embedding: list[float],
    mode: RetrievalMode,
    top_k: int,
    candidates: int,
    rrf_k: int,
    document_ids: Sequence[uuid.UUID] | None = None,
) -> list[RetrievedChunk]:
    rankings: dict[str, list[int]] = {}
    if mode in (RetrievalMode.DENSE, RetrievalMode.HYBRID):
        rankings["dense"] = await dense_search(
            session, query_embedding, guest_id, candidates, document_ids
        )
    if mode in (RetrievalMode.KEYWORD, RetrievalMode.HYBRID):
        rankings["keyword"] = await keyword_search(
            session, query_text, guest_id, candidates, document_ids
        )

    fused = reciprocal_rank_fusion(rankings, rrf_k)[:top_k]
    if not fused:
        return []
    return await _load_chunks(session, fused, rankings, query_embedding, guest_id)


async def _load_chunks(
    session: AsyncSession,
    fused: list[tuple[int, float]],
    rankings: dict[str, list[int]],
    query_embedding: list[float],
    guest_id: uuid.UUID,
) -> list[RetrievedChunk]:
    similarity = (1 - Chunk.embedding.cosine_distance(query_embedding)).label("similarity")
    rows = await session.execute(
        select(Chunk, Document.filename, Document.title, similarity)
        .join(Document, Chunk.document_id == Document.id)
        .where(Chunk.id.in_([chunk_id for chunk_id, _ in fused]), visible_to(guest_id))
    )
    by_id = {row.Chunk.id: row for row in rows}
    positions = {name: {cid: i + 1 for i, cid in enumerate(ids)} for name, ids in rankings.items()}

    results = []
    for chunk_id, score in fused:
        row = by_id.get(chunk_id)
        if row is None:
            continue
        results.append(
            RetrievedChunk(
                chunk_id=chunk_id,
                document_id=row.Chunk.document_id,
                filename=row.filename,
                title=row.title,
                page=row.Chunk.page,
                heading=row.Chunk.heading,
                text=row.Chunk.text,
                similarity=float(row.similarity),
                fused_score=score,
                ranks={name: pos[chunk_id] for name, pos in positions.items() if chunk_id in pos},
            )
        )
    return results
