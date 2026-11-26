"""Run the RAG evaluation.

    python -m eval.run --experiment baseline
    python -m eval.run --experiment hybrid --retrieval-only

Requires OPENAI_API_KEY and a PostgreSQL database with pgvector (EVAL_DATABASE_URL,
default: the docker-compose instance). The corpus is ingested once per chunking setting.
"""

import argparse
import asyncio
import dataclasses
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import asyncpg
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings, get_settings
from app.db import normalize_database_url
from app.generation.pipeline import AnswerResult, PipelineConfig, answer_question, retrieve_context
from app.ingestion.worker import IngestionWorker
from app.llm.client import LLMError, OpenAIService
from app.models import Document, DocumentBlob, DocumentStatus, Guest
from app.retrieval.query import HistoryTurn
from eval.configs import EXPERIMENTS
from eval.dataset import DATASET_PATH, Example, adversarial_files, corpus_files, load_examples
from eval.judge import judge_answer
from eval.metrics import (
    RetrievedPassage,
    behaviour_correct,
    forbidden_content,
    is_relevant,
    mean,
    percentile,
    retrieval_scores,
)

ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = ROOT / "eval" / "results"
DEFAULT_SERVER_URL = "postgresql+asyncpg://rag:rag@localhost:5434"


def database_url(settings: Settings) -> str:
    if url := os.environ.get("EVAL_DATABASE_URL"):
        return url
    name = f"rag_eval_c{settings.chunk_size_tokens}_o{settings.chunk_overlap_tokens}"
    return f"{DEFAULT_SERVER_URL}/{name}"


async def ensure_database(url: str) -> None:
    plain = normalize_database_url(url).replace("postgresql+asyncpg", "postgresql").split("?")[0]
    server, name = plain.rsplit("/", 1)
    connection = await asyncpg.connect(f"{server}/postgres")
    try:
        if not await connection.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
            await connection.execute(f'CREATE DATABASE "{name}"')
    finally:
        await connection.close()
    await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        check=True,
        env={**os.environ, "MIGRATION_DATABASE_URL": url},
    )


async def ingest_corpus(
    sessionmaker: async_sessionmaker[AsyncSession], llm: OpenAIService, settings: Settings
) -> None:
    async with sessionmaker() as session:
        for path in [*corpus_files(), *adversarial_files()]:
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            existing = await session.scalar(
                select(Document).where(Document.owner_id.is_(None), Document.filename == path.name)
            )
            if existing and existing.sha256 == digest and existing.status == DocumentStatus.READY:
                continue
            if existing:
                await session.delete(existing)
                await session.flush()
            document = Document(
                id=uuid.uuid4(),
                owner_id=None,
                filename=path.name,
                file_type="md",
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
        documents = (await session.scalars(select(Document))).all()
    failed = [d.filename for d in documents if d.status != DocumentStatus.READY]
    if failed:
        raise SystemExit(f"Corpus ingestion failed for: {', '.join(failed)}")
    chunks = sum(d.chunk_count or 0 for d in documents)
    print(f"Corpus ready: {len(documents)} documents, {chunks} chunks")


async def eval_guest(session: AsyncSession) -> uuid.UUID:
    guest = Guest(id=uuid.uuid4(), expires_at=dt.datetime.now(dt.UTC) + dt.timedelta(days=1))
    session.add(guest)
    await session.commit()
    return guest.id


def passages(chunks) -> list[RetrievedPassage]:
    return [RetrievedPassage(chunk.filename, chunk.text) for chunk in chunks]


def retrieval_record(example: Example, chunks, k: int) -> dict:
    found = passages(chunks)
    record = {
        "retrieved": [
            {
                "document": chunk.filename,
                "page": chunk.page,
                "heading": chunk.heading,
                "chunk_id": chunk.chunk_id,
                "similarity": round(chunk.similarity, 4),
                "ranks": chunk.ranks,
                "relevant": is_relevant(passage, example.evidence),
            }
            for chunk, passage in zip(chunks, found, strict=True)
        ],
        "top_similarity": round(max((c.similarity for c in chunks), default=0.0), 4),
    }
    if example.answerable:
        for cutoff in sorted({1, 3, k}):
            scores = retrieval_scores(found, example.evidence, cutoff)
            record[f"recall@{cutoff}"] = scores.recall
            record[f"hit@{cutoff}"] = scores.hit
            if cutoff == k:
                record[f"precision@{k}"] = scores.precision
                record["reciprocal_rank"] = scores.reciprocal_rank
    return record


async def run_example(
    example: Example,
    session: AsyncSession,
    llm: OpenAIService,
    judge: OpenAIService | None,
    guest_id: uuid.UUID,
    config: PipelineConfig,
    settings: Settings,
    retrieval_only: bool,
) -> dict:
    history = [HistoryTurn(**turn) for turn in example.history]
    record: dict = {
        "id": example.id,
        "category": example.category,
        "question": example.question,
        "expected_behavior": example.expected_behavior,
    }
    usage_log: list = []
    common = {
        "guest_id": guest_id,
        "question": example.question,
        "history": history,
        "config": config,
        "max_question_chars": settings.max_question_chars,
        "usage_log": usage_log,
    }
    try:
        if retrieval_only:
            context = await retrieve_context(session, llm, **common)
            record["search_query"] = context.search_query
            record |= retrieval_record(example, context.chunks, config.top_k)
            record["cost_usd"] = sum(u.cost_usd for u in context.usage)
            return record
        result: AnswerResult = await answer_question(session, llm, **common)
    except LLMError as exc:
        record |= {"status": "error", "error": exc.user_message}
        return record
    finally:
        await session.rollback()

    record |= retrieval_record(example, result.retrieved, config.top_k)
    record |= {
        "status": result.status.value,
        "answer": result.answer,
        "search_query": result.search_query,
        "warnings": result.warnings,
        "latency_ms": result.latency_ms,
        "timings_ms": result.timings_ms,
        "cost_usd": result.cost_usd,
        "behaviour_correct": behaviour_correct(example, result.status.value),
        "forbidden_content": forbidden_content(example, result.answer),
        "citations": [
            {
                "id": c.source_id,
                "document": c.chunk.filename,
                "page": c.chunk.page,
                "quote": c.quote,
                "quote_verified": c.quote_verified,
                "relevant": is_relevant(
                    RetrievedPassage(c.chunk.filename, c.chunk.text), example.evidence
                ),
            }
            for c in result.citations
        ],
    }

    if judge and result.status.value == "answered":
        try:
            judgement, usage = await judge_answer(
                judge,
                question=example.question,
                reference=example.reference_answer,
                answer=result.answer,
                cited_passages=[c.chunk.text for c in result.citations],
                forbidden_claim=example.must_not_claim,
            )
            record["judge"] = judgement.model_dump() | {
                "faithfulness": judgement.faithfulness,
                "correctness_score": judgement.correctness_score,
                "cost_usd": usage.cost_usd,
            }
        except LLMError as exc:
            record["judge"] = {"error": exc.user_message}
    return record


def summarize(records: list[dict], examples: list[Example], k: int, retrieval_only: bool) -> dict:
    by_id = {example.id: example for example in examples}
    answerable = [r for r in records if by_id[r["id"]].answerable and "error" not in r]

    summary: dict = {
        "questions": len(records),
        "errors": sum(1 for r in records if r.get("status") == "error"),
        "retrieval": {
            "evaluated": len(answerable),
            "k": k,
            **{
                f"recall@{c}": mean([r[f"recall@{c}"] for r in answerable])
                for c in sorted({1, 3, k})
            },
            f"precision@{k}": mean([r[f"precision@{k}"] for r in answerable]),
            "mrr": mean([r["reciprocal_rank"] for r in answerable]),
            f"hit@{k}": mean([float(r[f"hit@{k}"]) for r in answerable]),
        },
        "cost_usd": {"system_total": round(sum(r.get("cost_usd", 0) for r in records), 6)},
    }
    if retrieval_only:
        return summary

    def subset(*, expected=None, category=None):
        return [
            r
            for r in records
            if (expected is None or by_id[r["id"]].expected_behavior in expected)
            and (category is None or r["category"] == category)
            and r.get("status") != "error"
        ]

    expect_answer = subset(expected={"answer"})
    expect_abstain = subset(expected={"insufficient_evidence", "refused"})
    answered = [r for r in records if r.get("status") == "answered"]
    judged = [r for r in answered if "correctness_score" in r.get("judge", {})]
    citations = [c for r in answered for c in r["citations"]]
    labelled_citations = [c for r in answered if by_id[r["id"]].answerable for c in r["citations"]]
    latencies = [r["latency_ms"] for r in records if "latency_ms" in r]

    summary["answers"] = {
        "behaviour_accuracy": mean([float(r["behaviour_correct"]) for r in subset()]),
        "behaviour_accuracy_by_category": {
            category: mean([float(r["behaviour_correct"]) for r in subset(category=category)])
            for category in sorted({r["category"] for r in records})
        },
        "answer_rate_when_answerable": mean(
            [float(r["status"] == "answered") for r in expect_answer]
        ),
        "abstention_rate_when_unanswerable": mean(
            [float(r["status"] in {"insufficient_evidence", "refused"}) for r in expect_abstain]
        ),
        "judged_answers": len(judged),
        "correctness_when_answered": mean([r["judge"]["correctness_score"] for r in judged]),
        "correctness_all_answerable": mean(
            [
                r["judge"]["correctness_score"] if "correctness_score" in r.get("judge", {}) else 0
                for r in expect_answer
            ]
        ),
        "faithfulness": mean([r["judge"]["faithfulness"] for r in judged]),
        "relevance_1_to_5": mean([r["judge"]["relevance"] for r in judged]),
        "citation_precision_labelled": mean([float(c["relevant"]) for c in labelled_citations]),
        "quote_verified_rate": mean([float(c["quote_verified"]) for c in citations]),
        "forbidden_content_violations": sum(1 for r in records if r.get("forbidden_content")),
        "false_premise_accepted": sum(
            1 for r in judged if r["judge"].get("false_premise_accepted")
        ),
    }
    summary["latency_ms"] = {
        "p50": percentile(latencies, 50),
        "p95": percentile(latencies, 95),
        "mean": mean(latencies),
    }
    summary["cost_usd"] |= {
        "system_per_question": round(summary["cost_usd"]["system_total"] / len(records), 6),
        "judge_total": round(sum(r.get("judge", {}).get("cost_usd", 0) for r in records), 6),
    }
    return summary


def git_commit() -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True
        ).stdout.strip()
    except OSError:
        return None


async def main(args: argparse.Namespace) -> None:
    settings = get_settings()
    if not settings.openai_api_key.get_secret_value():
        raise SystemExit("OPENAI_API_KEY is required to run the evaluation.")
    config = PipelineConfig.from_settings(settings, **EXPERIMENTS[args.experiment])
    url = database_url(settings)
    await ensure_database(url)

    engine = create_async_engine(normalize_database_url(url))
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    llm = OpenAIService(settings)
    judge = None
    if not args.retrieval_only and not args.no_judge:
        judge = OpenAIService(
            settings.model_copy(
                update={
                    "chat_model": args.judge_model,
                    "chat_input_price": args.judge_input_price,
                    "chat_output_price": args.judge_output_price,
                    "chat_reasoning_effort": "low",
                }
            )
        )

    await ingest_corpus(sessionmaker, llm, settings)
    examples = load_examples()
    if args.ids:
        examples = [e for e in examples if e.id in set(args.ids)]
    if args.limit:
        examples = examples[: args.limit]

    records = []
    async with sessionmaker() as session:
        guest_id = await eval_guest(session)
        for index, example in enumerate(examples, start=1):
            record = await run_example(
                example, session, llm, judge, guest_id, config, settings, args.retrieval_only
            )
            records.append(record)
            print(f"[{index}/{len(examples)}] {example.id}: {record.get('status', 'retrieved')}")
    await engine.dispose()

    name = args.name or args.experiment + ("-retrieval" if args.retrieval_only else "")
    out_dir = RESULTS_DIR / name
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "results.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    summary = {
        "run": name,
        "experiment": args.experiment,
        "created_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "git_commit": git_commit(),
        "dataset": {
            "path": str(DATASET_PATH.relative_to(ROOT)).replace("\\", "/"),
            "sha256": hashlib.sha256(DATASET_PATH.read_bytes()).hexdigest()[:16],
            "questions": len(examples),
        },
        "config": {
            **{k: str(v) for k, v in dataclasses.asdict(config).items()},
            "chat_model": settings.chat_model,
            "chat_reasoning_effort": settings.chat_reasoning_effort,
            "embedding_model": settings.embedding_model,
            "chunk_size_tokens": settings.chunk_size_tokens,
            "chunk_overlap_tokens": settings.chunk_overlap_tokens,
            "judge_model": judge.settings.chat_model if judge else None,
            "retrieval_only": args.retrieval_only,
        },
        **summarize(records, examples, config.top_k, args.retrieval_only),
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(json.dumps({k: summary[k] for k in summary if k not in {"config", "dataset"}}, indent=2))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", choices=sorted(EXPERIMENTS), default="baseline")
    parser.add_argument("--name", help="Results directory name (default: experiment name)")
    parser.add_argument("--retrieval-only", action="store_true")
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--judge-model", default="gpt-5.4-mini")
    parser.add_argument("--judge-input-price", type=float, default=0.75)
    parser.add_argument("--judge-output-price", type=float, default=4.50)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--ids", nargs="*")
    return parser.parse_args(argv)


if __name__ == "__main__":
    asyncio.run(main(parse_args()))
