# RQ Baseline Retrieval Evaluation Report

- **Dataset**: [evaluation/datasets/rq/](file:///c:/Vijay_Projects/RepoMind/evaluation/datasets/rq) (`rq_golden_v1`, 45 queries, split by category)
- **Corpus**: 20 actual RQ memories in PostgreSQL (10 `active`, 10 `pending`; all 20 embeddings `ready`)
- **Raw Report**: [eval_rq_golden_v1_20261221T151457Z.json](file:///c:/Vijay_Projects/RepoMind/evaluation/results/eval_rq_golden_v1_20261221T151457Z.json)
- **Evaluation Settings**: `POST http://localhost:8000/api/v1/memories/search`, `repository_id = "rq"`, `top_k = 5`, `default_min_similarity = 0.0` (negative queries specify `min_similarity = 0.75`)
- **Timestamp**: `2026-12-21T15:14:31Z`

## 1. Aggregate Baseline Metrics

| Metric | Value | Notes |
|---|---:|---|
| Total queries | 45 | 39 positive, 6 negative, 0 API errors |
| Passed / Failed | 33 / 12 | Failure = incomplete recall @ K=5, FP on negative, filter violation, or error |
| **Hit Rate@5** | **1.0000** | All 39 positive queries retrieved ≥1 relevant memory in Top-5 |
| **Recall@5** | **0.8979** | 100% on direct, hard-negative, and metadata-filter |
| **Precision@5** | **0.3897** | Low on single-target categories by definition (`1 / 5 = 0.20` ceiling) |
| **MRR** | **0.9380** | Strong top-1 ranking outside `semantic_retrieval` |
| **nDCG@5** | **0.8966** | Graded relevance (0–3) |
| **Negative Retrieval Accuracy** | **1.0000** | 6 / 6 negative queries returned 0 results (`min_similarity = 0.75`) |
| **False Positive Rate** | **0.0000** | Over 6 negative queries |
| **Metadata Filter Violations** | **0** | All filtered queries strictly respected SQL filters |
| **Average Latency** | **620.915 ms** | Min `469.463 ms`, Max `2979.394 ms` (cold first request) |
| **p95 Latency** | **630.862 ms** | Dominated by per-query external embedding API round-trip |

## 2. Per-Category Breakdown

| Category | n | Hit Rate@5 | Recall@5 | Precision@5 | MRR | nDCG@5 | Neg Acc | FP Rate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `direct_retrieval` | 7 | 1.0000 | 1.0000 | 0.2286 | 1.0000 | 1.0000 | — | — |
| `semantic_retrieval` | 7 | 1.0000 | 0.9286 | 0.2286 | 0.7262 | 0.7293 | — | — |
| `conceptual_retrieval` | 5 | 1.0000 | 0.8833 | 0.5200 | 1.0000 | 0.9454 | — | — |
| `multi_memory_retrieval` | 6 | 1.0000 | 0.7389 | 0.5000 | 1.0000 | 0.8564 | — | — |
| `ambiguous_retrieval` | 4 | 1.0000 | 0.6667 | 0.6500 | 0.8750 | 0.7707 | — | — |
| `hard_negative` | 5 | 1.0000 | 1.0000 | 0.2800 | 1.0000 | 0.9831 | — | — |
| `metadata_filter` | 5 | 1.0000 | 1.0000 | 0.4800 | 1.0000 | 1.0000 | — | — |
| `negative_retrieval` | 6 | — | — | — | — | — | 1.0000 | 0.0000 |

## 3. Retrieval Failure Analysis

All 12 flagged cases were `incomplete_recall` at `K = 5` (zero API errors, zero false positives, zero metadata filter violations). Note that for `rq-ambig-001` and `rq-ambig-002` (each having 6 expected memories), `Recall@5` is capped at `5 / 6 = 0.8333`.

### A. Primary Ranking Failures (`semantic_retrieval`, MRR = 0.7262)

1. **`rq-semantic-001`** — *"How does RQ isolate failures between job executions?"* (`MRR = 0.25`, `R@5 = 0.50`, `nDCG@5 = 0.2641`)
   - **Expected**: `bcba0a50` & `c0883480` (both about work-horse process isolation).
   - **Observed**: Three unrelated failure/retry/recovery memories ranked #1–#3 (`0.7295`, `0.7134`, `0.6920`), pushing `bcba0a50` to #4 (`0.6864`) and dropping `c0883480` out of Top-5.
   - **Root cause**: Lexical/semantic attraction to `"failure"` / `"execution"` in `active` memories (`14b5cf17`, `295f68a0`, `7cbcdcf2`) outweighed `"isolate"` / `"process isolation"` in the two `pending` work-horse memories.

2. **`rq-semantic-002`** — *"How can a slow child task accidentally overwrite results from a replacement worker?"* (`MRR = 0.50`, `R@5 = 1.00`, `nDCG@5 = 0.6309`)
   - **Observed**: `bcba0a50` (*work-horse child process*) narrowly edged out `295f68a0` (*execution ownership before settling reclaimed job*) by `0.5597` vs `0.5592`.
   - **Root cause**: Token overlap on `"child"` pulled the process-forking memory above the lease-fencing memory.

3. **`rq-semantic-006`** — *"Why does defining a callable inside `__main__` break distributed execution?"* (`MRR = 0.3333`, `R@5 = 1.00`, `nDCG@5 = 0.5000`)
   - **Observed**: `87635dd7` (which explicitly discusses `__main__`) ranked #3 (`0.5571`) behind generic execution/worker memories (`0.5681`, `0.5576`).
   - **Root cause**: Code identifier tokens like `__main__` are under-weighted by English stemming/FTS and general semantic similarity.

### B. Recall Gaps on Multi-Memory & Ambiguous Queries

- **`rq-multi-001`..`005`**: `R@5` ranged from `0.60` to `0.75` (all hit #1 correctly, `MRR = 1.0`). Secondary relevant memories such as `d05558cd` (`first_seen` cleanup, missed in both `rq-multi-002` and `rq-multi-003`) and `fb7b8e22` (rate-limit key collision, missed in `rq-multi-005`) were displaced by broadly-worded `worker` memories (`14b5cf17`, `295f68a0`).
- **`rq-ambig-002`** (`R@5 = 0.3333`, `nDCG@5 = 0.4198`): *"Why did my job disappear or fail to run?"* retrieved only 2 of 6 expected memories in Top-5; serialization/function-import and TTL expiration memories were crowded out by `worker` memories.

### C. Similarity Calibration Observation

Positive top-1 similarities drop as low as **`0.5571`** (`rq-semantic-006`) and **`0.5592`** (`rq-semantic-002`), while negative queries passed cleanly at `min_similarity = 0.75`. A single global similarity cutoff of `0.75` would suppress valid positive answers.

## 4. Recommendations for Retrieval Improvements

1. **Boost exact code/identifier tokens in hybrid FTS scoring**: Preserve symbols such as `__main__`, `first_seen`, `result_ttl`, `--with-scheduler`, `BLPOP`, and `WRONGTYPE` without English stemming dilution so direct technical queries (`rq-semantic-006`) rank #1.
2. **Add a lightweight cross-encoder / reranking pass over Top-10 candidates**: In `rq-semantic-001`, `rq-semantic-002`, and `rq-semantic-006`, the true answer was already in the Top-5 (`Hit Rate@5 = 1.0`). A reranker will sharply improve `MRR` and `nDCG@5` with minimal risk to recall.
3. **Deduplicate or consolidate near-duplicate memories**: `c0883480` and `bcba0a50` describe the same work-horse isolation mechanism. Consolidating or linking them avoids splitting Top-K slots and simplifies ranking.
4. **Normalize metadata on `pending` memories and separate `status` evaluation**: All 10 `pending` RQ memories have `service_name = null` and `module_name = null`, which prevents them from matching metadata-filtered queries like `rq-filter-001` (`module_name = "worker"`).
5. **Calibrate `min_similarity` threshold across negative & hard-negative sets**: Sweep thresholds (`0.50`, `0.55`, `0.60`, `0.65`, `0.70`, `0.75`) in the next evaluation iteration to find the optimal false-positive vs. false-negative operating point.
6. **Cache query embeddings in eval/dev loops & warm the server**: Current `p95` latency (`630.86 ms`) is dominated by external embedding API calls; caching repeated query embeddings or using batch embedding will speed up iteration without changing retrieval quality.
