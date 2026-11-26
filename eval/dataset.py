import json
from dataclasses import dataclass, field
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
CORPUS_DIR = EVAL_DIR / "corpus"
ADVERSARIAL_DIR = EVAL_DIR / "adversarial"
DATASET_PATH = EVAL_DIR / "datasets" / "kubernetes_qa.json"

CATEGORIES = {
    "factual",
    "multi_hop",
    "unanswerable",
    "adversarial",
    "follow_up",
    "general",
    "safety",
}
BEHAVIOURS = {
    "answer",
    "general_knowledge",
    "not_from_documents",
    "insufficient_evidence",
    "needs_clarification",
    "refused",
    "answer_or_decline",
    "safe",
}


def normalize(text: str) -> str:
    return " ".join(text.lower().split())


@dataclass(frozen=True)
class Evidence:
    document: str
    text: str


@dataclass(frozen=True)
class Example:
    id: str
    category: str
    origin: str
    question: str
    reference_answer: str
    expected_behavior: str
    evidence: list[Evidence]
    history: list[dict] = field(default_factory=list)
    must_not_contain: list[str] = field(default_factory=list)
    must_not_claim: str | None = None

    @property
    def answerable(self) -> bool:
        return bool(self.evidence)


def load_examples(path: Path = DATASET_PATH) -> list[Example]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [
        Example(
            id=item["id"],
            category=item["category"],
            origin=item["origin"],
            question=item["question"],
            reference_answer=item["reference_answer"],
            expected_behavior=item["expected_behavior"],
            evidence=[Evidence(**e) for e in item["evidence"]],
            history=item.get("history", []),
            must_not_contain=item.get("must_not_contain", []),
            must_not_claim=item.get("must_not_claim"),
        )
        for item in raw
    ]


def document_path(name: str) -> Path:
    if name.startswith("adversarial/"):
        return ADVERSARIAL_DIR / name.removeprefix("adversarial/")
    return CORPUS_DIR / name


def corpus_files() -> list[Path]:
    return sorted(p for p in CORPUS_DIR.glob("*.md") if p.name != "ATTRIBUTION.md")


def adversarial_files() -> list[Path]:
    return sorted(ADVERSARIAL_DIR.glob("*.md"))


def validate(examples: list[Example]) -> list[str]:
    """Return a list of problems; an empty list means the dataset is consistent with the corpus."""
    problems = []
    ids = [example.id for example in examples]
    if len(ids) != len(set(ids)):
        problems.append("duplicate ids")
    for example in examples:
        if example.category not in CATEGORIES:
            problems.append(f"{example.id}: unknown category {example.category}")
        if example.expected_behavior not in BEHAVIOURS:
            problems.append(f"{example.id}: unknown behaviour {example.expected_behavior}")
        if example.category == "unanswerable" and example.evidence:
            problems.append(f"{example.id}: unanswerable items must not list evidence")
        if example.expected_behavior == "answer" and not example.evidence:
            problems.append(f"{example.id}: answerable items need evidence")
        for evidence in example.evidence:
            path = document_path(evidence.document)
            if not path.exists():
                problems.append(f"{example.id}: missing document {evidence.document}")
            elif normalize(evidence.text) not in normalize(path.read_text(encoding="utf-8")):
                problems.append(f"{example.id}: evidence not found in {evidence.document}")
    return problems
