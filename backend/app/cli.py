"""Administrative commands.

python -m app.cli seed eval/corpus      # load the shared demo corpus
python -m app.cli unseed guide.md       # remove a shared document
"""

import argparse
import asyncio
from pathlib import Path

from sqlalchemy import delete

from app.config import get_settings
from app.db import dispose_engine, get_sessionmaker
from app.guardrails.uploads import EXTENSION_TYPES
from app.ingestion.shared import ingest_shared_documents
from app.llm.client import OpenAIService
from app.models import Document


def collect(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        path = Path(raw)
        candidates = sorted(path.iterdir()) if path.is_dir() else [path]
        files += [
            p
            for p in candidates
            if p.is_file() and p.suffix.lower() in EXTENSION_TYPES and p.name != "ATTRIBUTION.md"
        ]
    return files


async def seed(paths: list[str]) -> None:
    settings = get_settings()
    files = collect(paths)
    documents = await ingest_shared_documents(
        get_sessionmaker(), OpenAIService(settings), settings, files
    )
    for document in documents:
        detail = document.error or f"{document.chunk_count} chunks"
        print(f"{document.status.value:<10} {document.filename} ({detail})")
    await dispose_engine()


async def unseed(filenames: list[str]) -> None:
    async with get_sessionmaker()() as session:
        result = await session.execute(
            delete(Document).where(Document.owner_id.is_(None), Document.filename.in_(filenames))
        )
        await session.commit()
    print(f"Removed {result.rowcount} shared documents")
    await dispose_engine()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed", help="Add files or directories to the shared corpus").add_argument(
        "paths", nargs="+"
    )
    commands.add_parser("unseed", help="Remove shared documents by filename").add_argument(
        "filenames", nargs="+"
    )
    args = parser.parse_args()
    if args.command == "seed":
        asyncio.run(seed(args.paths))
    else:
        asyncio.run(unseed(args.filenames))


if __name__ == "__main__":
    main()
