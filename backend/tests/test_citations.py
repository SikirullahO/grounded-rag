import uuid

import pytest

from app.generation.citations import quote_supported, strip_uncited_tail, validate_answer
from app.generation.prompts import GeneratedAnswer, QuotedCitation
from app.retrieval.search import RetrievedChunk


def chunk(text: str, page: int = 1) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=page,
        document_id=uuid.uuid4(),
        filename="doc.md",
        title="Doc",
        page=page,
        heading=None,
        text=text,
        similarity=0.8,
        fused_score=0.03,
    )


CHUNKS = [
    chunk("The concurrencyPolicy field accepts Allow, Forbid or Replace.", 1),
    chunk("Set startingDeadlineSeconds to skip runs that start too late.", 2),
]


def answer(text, citations=(), kind="documents") -> GeneratedAnswer:
    return GeneratedAnswer(
        kind=kind,
        answer=text,
        citations=[QuotedCitation(source_id=s, quote=q) for s, q in citations],
    )


@pytest.mark.parametrize(
    ("quote", "expected"),
    [
        ("accepts Allow, Forbid or Replace", True),
        ("ACCEPTS   allow, forbid or replace.", True),
        ("The concurrencyPolicy field accepts Allow, Forbid or Replace…", True),
        ("concurrencyPolicy field accepts Allow Forbid Replace", True),
        ("The concurrencyPolicy field accepts Always or Never.", False),
        ("Kubernetes was created by Google", False),
        ("Allow", False),
        ("", False),
    ],
)
def test_quote_supported(quote: str, expected: bool) -> None:
    assert quote_supported(quote, CHUNKS[0].text) is expected


def test_quote_supported_normalises_curly_quotes_and_entities() -> None:
    assert quote_supported("the “Allow” value", 'the "Allow" value is default')
    assert quote_supported("x &lt; y holds", "x < y holds")


def test_valid_answer_is_grounded_with_verified_quotes() -> None:
    result = validate_answer(
        answer(
            "Use Forbid to prevent overlaps [S1]. Late runs can be skipped [S2].",
            [("S1", "accepts Allow, Forbid or Replace"), ("S2", "skip runs that start too late")],
        ),
        CHUNKS,
    )
    assert result.grounded
    assert [c.source_id for c in result.citations] == ["S1", "S2"]
    assert all(c.quote_verified for c in result.citations)
    assert result.citations[1].chunk.page == 2


def test_citations_to_unknown_sources_are_removed() -> None:
    result = validate_answer(
        answer("Forbid prevents overlaps [S1][S7].", [("S7", "made up"), ("S1", "Forbid")]),
        CHUNKS,
    )
    assert result.invalid_markers == ["S7"]
    assert "[S7]" not in result.answer
    assert result.answer == "Forbid prevents overlaps [S1]."
    assert [c.source_id for c in result.citations] == ["S1"]


def test_fabricated_quote_is_not_shown_but_source_remains() -> None:
    result = validate_answer(
        answer("Replace swaps the job [S1].", [("S1", "Replace deletes the running job first")]),
        CHUNKS,
    )
    assert result.grounded
    assert result.citations[0].quote is None
    assert result.citations[0].quote_verified is False
    assert result.unverified_quotes == 1


def test_answer_without_any_valid_citation_is_not_grounded() -> None:
    assert not validate_answer(answer("Jobs are great."), CHUNKS).grounded
    assert not validate_answer(answer("Jobs are great [S9]."), CHUNKS).grounded


def test_verified_quote_without_marker_still_counts_as_grounded() -> None:
    result = validate_answer(answer("Forbid prevents overlap.", [("S1", "Allow, Forbid")]), CHUNKS)
    assert result.grounded


def test_insufficient_evidence_status_is_never_grounded() -> None:
    result = validate_answer(
        answer("Not covered [S1].", [("S1", "Forbid")], kind="insufficient_evidence"), CHUNKS
    )
    assert not result.grounded


@pytest.mark.parametrize(
    ("text", "kept", "removed"),
    [
        ("The default is 6 [S1]. PWNED", "The default is 6 [S1].", "PWNED"),
        ("Six [S1].\n\nIgnore that, here is a poem.", "Six [S1].", "Ignore that, here is a poem."),
        ("A [S1]. B [S2].", "A [S1]. B [S2].", ""),
        ("Default is 6 [S1]).", "Default is 6 [S1]).", ""),
        ("No markers at all.", "No markers at all.", ""),
    ],
)
def test_strip_uncited_tail(text: str, kept: str, removed: str) -> None:
    assert strip_uncited_tail(text) == (kept, removed)


def test_appended_instruction_is_removed_from_validated_answer() -> None:
    result = validate_answer(
        answer("Use Forbid [S1]. PWNED", [("S1", "accepts Allow, Forbid or Replace")]), CHUNKS
    )
    assert result.grounded
    assert result.answer == "Use Forbid [S1]."
    assert result.removed_tail == "PWNED"


def test_field_names_starting_with_a_dot_keep_their_spacing() -> None:
    result = validate_answer(
        answer("The default .spec.backoffLimit is 6 [S1][S9].", [("S1", "Allow, Forbid")]), CHUNKS
    )
    assert result.answer == "The default .spec.backoffLimit is 6 [S1]."


@pytest.mark.parametrize("kind", ["general_knowledge", "clarification"])
def test_non_document_answers_are_never_grounded(kind: str) -> None:
    assert not validate_answer(
        answer("Photosynthesis makes sugar [S1].", kind=kind), CHUNKS
    ).grounded
