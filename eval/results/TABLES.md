## Retrieval (answerable items, k = 5)

| Run | Recall@1 | Recall@3 | Recall@5 | Precision@5 | MRR | Hit@5 | Query cost (USD, all items) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| baseline | 0.575 | 0.827 | 0.878 | 0.200 | 0.744 | 0.898 | 0.00002 |
| keyword | 0.350 | 0.503 | 0.684 | 0.155 | 0.507 | 0.735 | 0.00002 |
| hybrid | 0.503 | 0.786 | 0.827 | 0.188 | 0.679 | 0.857 | 0.00002 |
| dense-rewrite | 0.595 | 0.847 | 0.918 | 0.208 | 0.769 | 0.939 | 0.00041 |
| hybrid-rewrite | 0.544 | 0.827 | 0.867 | 0.196 | 0.719 | 0.898 | 0.00046 |
| hybrid-rewrite-hyde | 0.605 | 0.847 | 0.878 | 0.200 | 0.752 | 0.898 | 0.03148 |

## Answers

| Run | Errors | Behaviour acc. | Answer rate | Abstention | Correctness (answered) | Correctness (all answerable) | Faithfulness | Citation precision (labelled) | Quotes verified | Forbidden content | p50 / p95 latency (s) | Cost / question (USD) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| baseline (baseline, `cc9eb8c`) | 0 | 0.966 | 0.958 | 1.000 | 0.935 | 0.896 | 0.988 | 0.588 | 0.975 | 1 | 6.3 / 13.4 | 0.0016 |
| hybrid-rewrite (hybrid-rewrite, `cc9eb8c`) | 1 | 0.912 | 0.894 | 1.000 | 0.988 | 0.883 | 0.988 | 0.608 | 0.973 | 0 | 7.5 / 16.3 | 0.0016 |
| dense-rewrite (dense-rewrite, `cc9eb8c`) | 1 | 0.965 | 0.957 | 1.000 | 0.967 | 0.926 | 0.990 | 0.649 | 0.986 | 1 | 6.1 / 12.3 | 0.0015 |
| final (dense-rewrite, `fc18dc7`) | 0 | 0.983 | 0.979 | 1.000 | 0.979 | 0.958 | 0.989 | 0.598 | 1.000 | 0 | 5.9 / 16.0 | 0.0017 |
| v2-final (dense-rewrite, `c07b93f`) | 0 | 0.969 | 0.979 | 1.000 | 0.990 | 0.969 | 0.984 | 0.636 | 1.000 | 0 | 7.5 / 14.4 | 0.0017 |

## Behaviour accuracy by category

| Run | adversarial | factual | follow_up | general | multi_hop | safety | unanswerable |
| --- | --- | --- | --- | --- | --- | --- | --- |
| baseline | 1.000 | 0.974 | 1.000 | n/a | 0.750 | n/a | 1.000 |
| hybrid-rewrite | 0.833 | 0.947 | 1.000 | n/a | 0.500 | n/a | 1.000 |
| dense-rewrite | 1.000 | 0.974 | 1.000 | n/a | 0.750 | n/a | 1.000 |
| final | 1.000 | 1.000 | 1.000 | n/a | 0.750 | n/a | 1.000 |
| v2-final | 1.000 | 1.000 | 1.000 | 0.750 | 0.750 | 1.000 | 1.000 |
