"""Render result tables from eval/results/*/summary.json as Markdown.

python -m eval.report > eval/results/TABLES.md
"""

import json
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"

RETRIEVAL_RUNS = [
    "baseline-retrieval",
    "keyword-retrieval",
    "hybrid-retrieval",
    "dense-rewrite-retrieval",
    "hybrid-rewrite-retrieval",
    "hybrid-rewrite-hyde-retrieval",
]
ANSWER_RUNS = ["baseline", "hybrid-rewrite", "dense-rewrite", "final", "v2-final"]


def load(run: str) -> dict | None:
    path = RESULTS / run / "summary.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def fmt(value, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def row(cells: list) -> str:
    return "| " + " | ".join(str(cell) for cell in cells) + " |"


def retrieval_table() -> list[str]:
    headers = ["Run", "Recall@1", "Recall@3", "Recall@5", "Precision@5", "MRR", "Hit@5"]
    lines = [row([*headers, "Query cost (USD, all items)"]), row(["---"] * (len(headers) + 1))]
    for run in RETRIEVAL_RUNS:
        s = load(run)
        if not s:
            continue
        r = s["retrieval"]
        metrics = ["recall@1", "recall@3", "recall@5", "precision@5", "mrr", "hit@5"]
        cost = f"{s['cost_usd']['system_total']:.5f}"
        lines.append(row([s["experiment"], *(fmt(r[m]) for m in metrics), cost]))
    return lines


def answer_table() -> list[str]:
    headers = [
        "Run",
        "Errors",
        "Behaviour acc.",
        "Answer rate",
        "Abstention",
        "Correctness (answered)",
        "Correctness (all answerable)",
        "Faithfulness",
        "Citation precision (labelled)",
        "Quotes verified",
        "Forbidden content",
        "p50 / p95 latency (s)",
        "Cost / question (USD)",
    ]
    metrics = [
        "behaviour_accuracy",
        "answer_rate_when_answerable",
        "abstention_rate_when_unanswerable",
        "correctness_when_answered",
        "correctness_all_answerable",
        "faithfulness",
        "citation_precision_labelled",
        "quote_verified_rate",
    ]
    lines = [row(headers), row(["---"] * len(headers))]
    for run in ANSWER_RUNS:
        s = load(run)
        if not s:
            continue
        a, lat = s["answers"], s["latency_ms"]
        lines.append(
            row(
                [
                    f"{run} ({s['experiment']}, `{s['git_commit']}`)",
                    s["errors"],
                    *(fmt(a[m]) for m in metrics),
                    a["forbidden_content_violations"],
                    f"{lat['p50'] / 1000:.1f} / {lat['p95'] / 1000:.1f}",
                    f"{s['cost_usd']['system_per_question']:.4f}",
                ]
            )
        )
    return lines


def category_table() -> list[str]:
    runs = [(run, load(run)) for run in ANSWER_RUNS]
    runs = [(run, s) for run, s in runs if s]
    categories = sorted(
        {c for _, s in runs for c in s["answers"]["behaviour_accuracy_by_category"]}
    )
    lines = [
        "| Run | " + " | ".join(categories) + " |",
        "| --- | " + " | ".join("---" for _ in categories) + " |",
    ]
    for run, s in runs:
        by = s["answers"]["behaviour_accuracy_by_category"]
        lines.append(f"| {run} | " + " | ".join(fmt(by.get(c)) for c in categories) + " |")
    return lines


if __name__ == "__main__":
    output = [
        "## Retrieval (answerable items, k = 5)",
        "",
        *retrieval_table(),
        "",
        "## Answers",
        "",
        *answer_table(),
        "",
        "## Behaviour accuracy by category",
        "",
        *category_table(),
    ]
    print("\n".join(output))
