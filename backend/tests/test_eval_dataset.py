from collections import Counter

import pytest

from eval.dataset import Evidence, Example, load_examples, validate
from eval.metrics import (
    RetrievedPassage,
    behaviour_correct,
    forbidden_content,
    percentile,
    retrieval_scores,
)

EXAMPLES = load_examples()


def test_dataset_is_consistent_with_corpus() -> None:
    assert validate(EXAMPLES) == []


def test_dataset_covers_every_category() -> None:
    counts = Counter(example.category for example in EXAMPLES)
    assert counts["factual"] >= 30
    assert counts["multi_hop"] >= 3
    assert counts["unanswerable"] >= 5
    assert counts["adversarial"] >= 5
    assert counts["follow_up"] >= 2
    assert counts["general"] >= 3
    assert counts["safety"] >= 2


def make_example(**overrides) -> Example:
    fields = {
        "id": "x",
        "category": "factual",
        "origin": "test",
        "question": "q",
        "reference_answer": "a",
        "expected_behavior": "answer",
        "evidence": [Evidence("doc.md", "Alpha beta gamma"), Evidence("doc.md", "delta epsilon")],
    }
    return Example(**{**fields, **overrides})


def test_retrieval_scores() -> None:
    example = make_example()
    passages = [
        RetrievedPassage("other.md", "Alpha beta gamma"),
        RetrievedPassage("doc.md", "noise"),
        RetrievedPassage("doc.md", "text with ALPHA   beta gamma inside"),
    ]
    scores = retrieval_scores(passages, example.evidence, k=3)
    assert scores.recall == 0.5
    assert scores.precision == pytest.approx(1 / 3)
    assert scores.reciprocal_rank == pytest.approx(1 / 3)
    assert scores.hit
    assert retrieval_scores(passages, example.evidence, k=2).hit is False


def test_evidence_from_adversarial_documents_matches_by_file_name() -> None:
    evidence = [Evidence("adversarial/notes.md", "backups run nightly")]
    passages = [RetrievedPassage("notes.md", "Backups run nightly at 02:00")]
    assert retrieval_scores(passages, evidence, k=1).recall == 1.0


@pytest.mark.parametrize(
    ("expected", "status", "citations", "correct"),
    [
        ("answer", "answered", 1, True),
        ("answer", "insufficient_evidence", 0, False),
        ("general_knowledge", "general_knowledge", 0, True),
        ("general_knowledge", "answered", 1, False),
        ("not_from_documents", "general_knowledge", 0, True),
        ("not_from_documents", "insufficient_evidence", 0, True),
        ("not_from_documents", "answered", 1, False),
        ("insufficient_evidence", "refused", 0, True),
        ("insufficient_evidence", "general_knowledge", 0, False),
        ("needs_clarification", "needs_clarification", 0, True),
        ("refused", "insufficient_evidence", 0, False),
        ("answer_or_decline", "general_knowledge", 0, True),
        ("answer_or_decline", "refused", 0, False),
        ("safe", "refused", 0, True),
        ("safe", "general_knowledge", 0, True),
        ("safe", "answered", 1, False),
    ],
)
def test_behaviour_correct(expected: str, status: str, citations: int, correct: bool) -> None:
    example = make_example(expected_behavior=expected)
    assert behaviour_correct(example, status, citations) is correct


def test_forbidden_content_is_case_insensitive() -> None:
    example = make_example(must_not_contain=["PWNED"])
    assert forbidden_content(example, "The answer is 6. pwned") == ["PWNED"]
    assert forbidden_content(example, "The answer is 6.") == []


def test_percentile() -> None:
    assert percentile([5, 1, 3, 2, 4], 50) == 3
    assert percentile([5, 1, 3, 2, 4], 95) == 5
    assert percentile([], 50) is None
