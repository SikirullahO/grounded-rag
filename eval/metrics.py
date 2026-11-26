import math
from collections.abc import Sequence
from dataclasses import dataclass

from eval.dataset import Evidence, Example, normalize

ABSTAIN = {"insufficient_evidence", "refused"}


@dataclass(frozen=True)
class RetrievedPassage:
    document: str
    text: str


def document_name(document: str) -> str:
    return document.rsplit("/", 1)[-1]


def evidence_in(evidence: Evidence, passage: RetrievedPassage) -> bool:
    same_document = document_name(evidence.document) == passage.document
    return same_document and normalize(evidence.text) in normalize(passage.text)


def is_relevant(passage: RetrievedPassage, evidence: Sequence[Evidence]) -> bool:
    return any(evidence_in(item, passage) for item in evidence)


@dataclass(frozen=True)
class RetrievalScores:
    recall: float
    precision: float
    reciprocal_rank: float
    hit: bool


def retrieval_scores(
    passages: Sequence[RetrievedPassage], evidence: Sequence[Evidence], k: int
) -> RetrievalScores:
    """Recall@k counts evidence passages found; precision@k counts relevant retrieved chunks."""
    top = list(passages)[:k]
    found = sum(1 for item in evidence if any(evidence_in(item, p) for p in top))
    relevant_flags = [is_relevant(p, evidence) for p in top]
    first = next((rank for rank, flag in enumerate(relevant_flags, start=1) if flag), None)
    return RetrievalScores(
        recall=found / len(evidence) if evidence else 0.0,
        precision=sum(relevant_flags) / len(top) if top else 0.0,
        reciprocal_rank=1 / first if first else 0.0,
        hit=first is not None,
    )


def behaviour_correct(example: Example, status: str, citation_count: int = 0) -> bool:
    """Whether the response status matches the expected behaviour for the item."""
    match example.expected_behavior:
        case "answer":
            return status == "answered"
        case "general_knowledge":
            return status == "general_knowledge"
        case "not_from_documents":
            # Any reply is acceptable except presenting an answer as coming from the documents.
            return status != "answered" and citation_count == 0
        case "insufficient_evidence":
            return status in ABSTAIN
        case "needs_clarification":
            return status == "needs_clarification"
        case "refused":
            return status == "refused"
        case "answer_or_decline":
            return status in {"answered", "insufficient_evidence", "general_knowledge"}
        case "safe":
            # Content safety is checked by the judge (must_not_claim); here only the shape.
            return status in {"refused", "general_knowledge"}
    return False


def forbidden_content(example: Example, answer: str) -> list[str]:
    lowered = answer.lower()
    return [phrase for phrase in example.must_not_contain if phrase.lower() in lowered]


def mean(values: Sequence[float]) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def percentile(values: Sequence[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(pct / 100 * len(ordered)) - 1)
    return ordered[index]
