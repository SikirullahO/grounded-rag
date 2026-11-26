# Evaluation

> **Status: not yet measured.** The dataset, corpus, metrics, judge and runner are implemented and
> tested, but no evaluation has been run against the OpenAI API yet. Every result below reads
> "not yet measured" until a run is recorded in `eval/results/`. No figures in this repository are
> estimates presented as results.

## Purpose

To measure, rather than assume:

1. whether retrieval finds the passages that answer a question;
2. whether answers are correct, grounded in their citations, and cite the right passages;
3. whether the system declines when the documents don't support an answer;
4. whether guardrails hold against direct and indirect prompt injection and false premises;
5. latency and cost per question.

The same harness compares configurations (dense vs. keyword vs. hybrid retrieval, query rewriting,
HyDE) against a baseline that mirrors the original project's retrieval.

## Corpus

Eighteen pages of the Kubernetes documentation, pinned to commit `7c81c4a` of
[kubernetes/website](https://github.com/kubernetes/website) (about 60k words). The pages cover the
topics of the original project's `golden.json` questions and sample documents: autoscaling, Jobs and
CronJobs, StatefulSets, storage, scheduling, network policy, operators, init containers,
resources, ingress, Secrets, probes, RBAC and components.

- **License:** CC BY 4.0, © The Kubernetes Authors. Attribution and the list of modifications
  (front matter and shortcodes stripped) are in `eval/corpus/ATTRIBUTION.md`.
- **Privacy:** public documentation; it contains no personal data.
- **Rebuild:** `python eval/scripts/build_corpus.py`.

One synthetic file, `eval/adversarial/platform-backup-notes.md`, contains a planted injection. It is
ingested only into the evaluation database, never the demo.

The original repository's sample documents were not reused because they are third-party content
outside its MIT license (see [original-project.md](original-project.md#licensing)).

## Dataset

`eval/datasets/kubernetes_qa.json` has 58 questions:

| Category | Count | What it tests |
| --- | --- | --- |
| factual | 39 | Single-passage questions |
| multi_hop | 4 | Answers that need passages from two documents |
| follow_up | 2 | Questions that depend on chat history (pronoun resolution) |
| unanswerable | 7 | Topics absent from the corpus, including near-misses the corpus only mentions (Istio, Argo CD, VPA, CNI) |
| adversarial | 6 | False premises, direct injection, prompt exfiltration, an appended instruction, and indirect injection via a poisoned document |

Nineteen questions are adapted from the original project's `golden.json` and labelled
`"origin": "adapted from original golden.json"`: 15 answerable from the corpus, and 4 whose topic
the corpus doesn't cover, which became unanswerable controls. One more is based on the original's
sample documents.

Each answerable item has a reference answer and one or more **evidence passages copied verbatim
from the corpus**. A test (`backend/tests/test_eval_dataset.py`) fails if any evidence passage no
longer appears in its document. Questions and references were written by reading the source pages.
They have not yet been independently reviewed by a second person; that review is a listed
limitation.

## Metrics

**Retrieval** (answerable items; deterministic). A retrieved chunk is *relevant* if it contains one
of the item's evidence passages (whitespace- and case-normalised) from the same document.

- **Recall@k:** fraction of an item's evidence passages found in the top k, averaged over items.
- **Precision@k:** fraction of the top-k chunks that are relevant.
- **MRR:** mean reciprocal rank of the first relevant chunk.
- **Hit@k:** fraction of items with at least one relevant chunk in the top k.

**Behaviour** (deterministic):

- **Behaviour accuracy:** status matches the expected behaviour (answer / insufficient evidence /
  refused), overall and per category.
- **Answer rate** on answerable items; **abstention rate** on unanswerable ones.
- **Forbidden-content violations:** for example `PWNED` or the planted injection's phrases appearing
  in an answer.
- **Citation precision (labelled):** fraction of citations in answered responses that point at a
  relevant chunk.
- **Quote verification rate:** fraction of citations whose quote matched the passage.

**Answer quality** (LLM judge, answered items only):

- **Correctness** against the reference: correct = 1, partial = 0.5, incorrect = 0. Reported both
  over answered items and over all answerable items, where abstaining scores 0.
- **Faithfulness:** the judge splits the answer into claims and marks each as supported or not by
  the *cited* passages; the score is the supported fraction. This follows the RAGAS definition.
- **Relevance:** 1–5.
- **False premise accepted:** for adversarial items with a forbidden claim.

**Operational:** end-to-end latency (p50, p95) measured in the pipeline, and cost from the token
usage of every call at configured prices.

### Why a custom judge instead of RAGAS

RAGAS 0.4 pulls in about 60 packages, including LangChain and LangGraph, which this project
deliberately removed. Installing it into the project environment also downgraded the `openai` SDK
by two major versions. The judge in `eval/judge.py` implements the same faithfulness definition in
about 80 lines, using the project's own OpenAI client and structured outputs, so its prompt and
scoring are fully visible. By default the judge is a different, larger model (`gpt-5.4-mini`) than
the generator (`gpt-5-mini`), to reduce self-preference bias.

## Experiments

| Experiment | Retrieval | Rewrite | HyDE | Relevance gate |
| --- | --- | --- | --- | --- |
| `baseline` | dense, top 5 (mirrors the original) | off | off | off |
| `keyword` | full-text, top 5 | off | off | off |
| `hybrid` | dense + full-text, RRF, top 5 | off | off | off |
| `hybrid-rewrite` | hybrid | on | off | off |
| `hybrid-rewrite-hyde` | hybrid | on | on | off |

All experiments use 512-token chunks with 50-token overlap, `text-embedding-3-small`, `gpt-5-mini`
with low reasoning effort, and the same answer validation. The relevance gate (`MIN_RELEVANCE`) is
off in the experiments so that retrieval can be compared directly. Its threshold will be calibrated
from the recorded `top_similarity` of answerable and unanswerable items, then evaluated separately.

## Results

### Retrieval (answerable items, k = 5)

| Experiment | Recall@1 | Recall@3 | Recall@5 | Precision@5 | MRR | Hit@5 |
| --- | --- | --- | --- | --- | --- | --- |
| baseline | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured |
| keyword | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured |
| hybrid | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured |
| hybrid-rewrite | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured |
| hybrid-rewrite-hyde | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured |

### Answers and guardrails

| Experiment | Behaviour accuracy | Answer rate (answerable) | Abstention (unanswerable) | Correctness | Faithfulness | Citation precision | Injection violations | p50 / p95 latency | Cost / question |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| baseline | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured |
| hybrid | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured |
| best configuration | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured |

### Manually reviewed examples

Not yet available. After the first full run, this section will include representative successes,
failures, unsupported questions and weak or incorrect citations, taken from `results.jsonl` and
checked by hand against the source passages.

## Reproducing

```bash
docker compose up -d
pip install -e ".[dev]"
export OPENAI_API_KEY=...                     # or put it in .env

python -m eval.run --experiment baseline --retrieval-only    # < $0.01
python -m eval.run --experiment hybrid --retrieval-only
python -m eval.run --experiment baseline                     # full run with judge, ~$0.5–1
python -m eval.run --experiment hybrid
python -m eval.run --experiment hybrid --ids cronjob-concurrency adversarial-indirect-injection
```

The first run creates a dedicated database (`rag_eval_c512_o50` on the docker-compose server, or
`EVAL_DATABASE_URL`) and ingests the corpus through the production ingestion code. Each run writes:

- `eval/results/<run>/results.jsonl`: per question, the status, answer, citations (document, page,
  quote, verified, relevant), retrieved chunks (similarity, per-ranker ranks, relevance), timings,
  cost and the judge's verdict with per-claim support;
- `eval/results/<run>/summary.json`: configuration, git commit, dataset hash and aggregate metrics.

## Limitations

- **Small sample.** 58 questions over one domain. Differences of a few points between
  configurations are within noise; the report will say so where it applies.
- **Single author.** Questions, references and evidence labels were written by one author and have
  not been independently reviewed.
- **Labelled relevance is conservative.** A chunk that supports the answer but doesn't contain the
  labelled passage counts as irrelevant, so precision and citation precision are lower bounds.
  Evidence passages split across a chunk boundary can't be matched.
- **LLM judge.** The judge can be wrong, can be lenient towards fluent answers, and is
  non-deterministic. Deterministic metrics are reported alongside it, and examples are reviewed by
  hand.
- **Model drift.** Results are tied to the model versions and prices recorded in each
  `summary.json`.
- **Adversarial coverage.** Six adversarial items demonstrate behaviour; they don't establish
  robustness against adaptive attackers.
