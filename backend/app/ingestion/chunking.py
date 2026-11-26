import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

import tiktoken

from app.ingestion.parsers import Section

SEPARATORS = ("\n\n", "\n", ". ", " ", "")


@dataclass(frozen=True)
class TextChunk:
    index: int
    text: str
    token_count: int
    page: int | None
    heading: str | None
    content_hash: str


@lru_cache
def _encoding() -> tiktoken.Encoding:
    # cl100k_base is the tokenizer used by the text-embedding-3 models.
    return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    return len(_encoding().encode(text, disallowed_special=()))


def split_text(
    text: str,
    chunk_size: int,
    overlap: int,
    length: Callable[[str], int] = count_tokens,
) -> list[str]:
    """Recursively split on progressively finer separators, then merge pieces up to chunk_size."""
    if overlap >= chunk_size:
        raise ValueError("overlap must be smaller than chunk_size")
    return [
        piece.strip()
        for piece in _split(text, SEPARATORS, chunk_size, overlap, length)
        if piece.strip()
    ]


def _split(
    text: str,
    separators: tuple[str, ...],
    chunk_size: int,
    overlap: int,
    length: Callable[[str], int],
) -> list[str]:
    separator = next((sep for sep in separators if sep == "" or sep in text), "")
    remaining = separators[separators.index(separator) + 1 :] if separator else ()

    if separator:
        parts = text.split(separator)
        pieces = [part + separator for part in parts[:-1]] + [parts[-1]]
    else:
        pieces = _split_by_tokens(text, chunk_size)

    chunks: list[str] = []
    pending: list[str] = []
    for piece in pieces:
        if not piece:
            continue
        if length(piece) > chunk_size:
            chunks.extend(_merge(pending, chunk_size, overlap, length))
            pending = []
            chunks.extend(_split(piece, remaining, chunk_size, overlap, length))
        else:
            pending.append(piece)
    chunks.extend(_merge(pending, chunk_size, overlap, length))
    return chunks


def _merge(
    pieces: list[str], chunk_size: int, overlap: int, length: Callable[[str], int]
) -> list[str]:
    chunks: list[str] = []
    window: list[str] = []
    for piece in pieces:
        if window and length("".join(window) + piece) > chunk_size:
            chunks.append("".join(window))
            while window and (
                length("".join(window)) > overlap or length("".join(window) + piece) > chunk_size
            ):
                window.pop(0)
        window.append(piece)
    if window:
        chunks.append("".join(window))
    return chunks


def _split_by_tokens(text: str, chunk_size: int) -> list[str]:
    tokens = _encoding().encode(text, disallowed_special=())
    return [
        _encoding().decode(tokens[i : i + chunk_size]) for i in range(0, len(tokens), chunk_size)
    ]


def chunk_sections(sections: list[Section], chunk_size: int, overlap: int) -> list[TextChunk]:
    """Chunk a document while keeping page and heading metadata.

    Consecutive short sections on the same page are merged so that small headed
    blocks do not become tiny, low-information chunks.
    """
    chunks: list[TextChunk] = []
    seen_hashes: set[str] = set()

    for group in _group_sections(sections, chunk_size):
        text = "\n\n".join(section.text for section in group)
        for piece in split_text(text, chunk_size, overlap):
            digest = hashlib.sha256(" ".join(piece.split()).lower().encode()).hexdigest()
            if digest in seen_hashes:
                continue
            seen_hashes.add(digest)
            chunks.append(
                TextChunk(
                    index=len(chunks),
                    text=piece,
                    token_count=count_tokens(piece),
                    page=group[0].page,
                    heading=group[0].heading,
                    content_hash=digest,
                )
            )
    return chunks


def _group_sections(sections: list[Section], chunk_size: int) -> list[list[Section]]:
    groups: list[list[Section]] = []
    current: list[Section] = []
    current_tokens = 0
    for section in sections:
        tokens = count_tokens(section.text)
        fits = current and current[0].page == section.page and current_tokens + tokens <= chunk_size
        if current and not fits:
            groups.append(current)
            current, current_tokens = [], 0
        current.append(section)
        current_tokens += tokens
    if current:
        groups.append(current)
    return groups
