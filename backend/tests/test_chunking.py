import pytest

from app.ingestion.chunking import chunk_sections, count_tokens, split_text
from app.ingestion.parsers import Section


def words(n: int, prefix: str = "word") -> str:
    return " ".join(f"{prefix}{i}" for i in range(n))


def test_short_text_is_a_single_chunk() -> None:
    assert split_text("A short paragraph.", chunk_size=50, overlap=5) == ["A short paragraph."]


def test_chunks_respect_token_limit() -> None:
    text = "\n\n".join(words(80, f"p{i}w") for i in range(6))
    chunks = split_text(text, chunk_size=120, overlap=20)
    assert len(chunks) > 1
    assert all(count_tokens(chunk) <= 120 for chunk in chunks)


def test_consecutive_chunks_overlap() -> None:
    text = ". ".join(f"Sentence number {i} talks about topic {i}" for i in range(60))
    chunks = split_text(text, chunk_size=60, overlap=15)
    assert len(chunks) > 2
    for previous, current in zip(chunks, chunks[1:], strict=False):
        tail = previous.split()[-3:]
        assert " ".join(tail) in current


def test_unbroken_text_falls_back_to_token_split() -> None:
    text = "x" * 5000
    chunks = split_text(text, chunk_size=100, overlap=10)
    assert all(count_tokens(chunk) <= 100 for chunk in chunks)
    assert "".join(chunks).count("x") >= 5000


def test_overlap_must_be_smaller_than_chunk_size() -> None:
    with pytest.raises(ValueError):
        split_text("text", chunk_size=10, overlap=10)


def test_chunk_sections_keeps_page_and_heading_metadata() -> None:
    sections = [
        Section(text="Intro\nShort intro.", heading="Intro", page=1),
        Section(text="Details\nMore details.", heading="Details", page=1),
        Section(text=words(400), heading="Long", page=2),
    ]
    chunks = chunk_sections(sections, chunk_size=128, overlap=16)
    first = chunks[0]
    assert first.page == 1 and first.heading == "Intro"
    assert "Short intro." in first.text and "More details." in first.text
    assert {c.page for c in chunks[1:]} == {2}
    assert [c.index for c in chunks] == list(range(len(chunks)))


def test_chunk_sections_does_not_merge_across_pages() -> None:
    sections = [Section(text="Page one.", page=1), Section(text="Page two.", page=2)]
    chunks = chunk_sections(sections, chunk_size=128, overlap=16)
    assert [(c.page, c.text) for c in chunks] == [(1, "Page one."), (2, "Page two.")]


def test_duplicate_chunks_are_removed() -> None:
    sections = [
        Section(text="Same boilerplate.", page=1),
        Section(text="Same  boilerplate.", page=2),
    ]
    assert len(chunk_sections(sections, chunk_size=128, overlap=16)) == 1
