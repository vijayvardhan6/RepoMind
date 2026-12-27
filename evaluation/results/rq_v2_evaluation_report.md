# RQ Retrieval Evaluation Report (`rq_golden_v2`)

- **Dataset**: [evaluation/datasets/rq/](file:///c:/Vijay_Projects/RepoMind/evaluation/datasets/rq) (`rq_golden_v2`, 45 queries: 39 positive, 6 negative, 8 categories)
- **Raw Report**: [eval_rq_golden_v2_20261226T103630Z.json](file:///c:/Vijay_Projects/RepoMind/evaluation/results/eval_rq_golden_v2_20261226T103630Z.json)
- **Prior Baseline (v1)**: [eval_rq_golden_v1_20261221T151457Z.json](file:///c:/Vijay_Projects/RepoMind/evaluation/results/eval_rq_golden_v1_20261221T151457Z.json)
- **Corpus**: 20 RQ memories in PostgreSQL (10 `active`, 10 `pending`)
- **Settings**: `POST http://localhost:8000/api/v1/memories/search`, `repository_id = "rq"`, `top_k = 5`, `default_min_similarity = 0.0` (negative queries specify `min_similarity = 0.75`)
- **Timestamp**: `2026-12-26T10:36:03Z`

## 1. Aggregate Metrics (v2 vs. v1)

| Metric | v2 (Audited) | v1 (Prior) | Delta | Notes |
|---|---:|---:|---:|---|
| Total queries | 45 | 45 | — | 39 positive, 6 negative, 0 API errors |
| Passed / Failed | 33 / 12 | 33 / 12 | — | All 12 failures are `incomplete_recall` at `K=5` |
| **Hit Rate@5** | **1.0000** | 1.0000 | `0.0000` | Every positive query retrieved ≥1 relevant memory in Top-5 |
| **Recall@5** | **0.8987** | 0.8979 | `+0.0008` | Eliminated `K=5` recall caps on `rq-ambig-001` & `rq-ambig-002` |
| **Precision@5** | **0.3744** | 0.3897 | `-0.0153` | Slightly fewer expected IDs after removing keyword-overlap noise |
| **MRR** | **0.9295** | 0.9380 | `-0.0085` | Newly exposed ranking error in `rq-semantic-007` |
| **nDCG@5** | **0.8973** | 0.8966 | `+0.0007` | Graded relevance (1–3) |
| **Negative Accuracy** | **1.0000** | 1.0000 | `0.0000` | 6 / 6 returned 0 results (`min_similarity = 0.75`) |
| **False Positive Rate** | **0.0000** | 0.0000 | `0.0000` | 0 false positives across 6 negative queries |
| **Filter Violations** | **0** | 0 | `0` | All metadata filters strictly respected |
| **Average Latency** | **584.98 ms** | 620.92 ms | `-35.93 ms` | Min `449.77 ms`, Max `2979.16 ms` (cold first request) |
| **p95 Latency** | **623.38 ms** | 630.86 ms | `-7.48 ms` | Dominated by external embedding API round-trip |

## 2. Per-Category Breakdown

| Category | n | Hit Rate@5 | Recall@5 | Precision@5 | MRR | nDCG@5 | Neg Acc | FP Rate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `direct_retrieval` | 7 | 1.0000 | 1.0000 | 0.2286 | 1.0000 | 1.0000 | — | — |
| `semantic_retrieval` | 7 | 1.0000 | 0.9286 | 0.2000 | 0.6786 | 0.7367 | — | — |
| `conceptual_retrieval` | 5 | 1.0000 | 0.8833 | 0.5200 | 1.0000 | 0.9454 | — | — |
| `multi_memory_retrieval` | 7 | 1.0000 | 0.7405 | 0.5143 | 1.0000 | 0.8433 | — | — |
| `ambiguous_retrieval` | 3 | 1.0000 | 0.6500 | 0.6000 | 0.8333 | 0.7444 | — | — |
| `hard_negative` | 5 | 1.0000 | 1.0000 | 0.2400 | 1.0000 | 0.9948 | — | — |
| `metadata_filter` | 5 | 1.0000 | 1.0000 | 0.4800 | 1.0000 | 1.0000 | — | — |
| `negative_retrieval` | 6 | — | — | — | — | — | 1.0000 | 0.0000 |

## 3. Retrieval Failure Analysis

All 12 flagged cases are `incomplete_recall` at `K=5` (0 API errors, 0 negative false positives, 0 filter violations).

### A. Dominant Root Cause: `active` `module=worker` Over-Ranking (Hubness)

Across all 12 failed queries, **21 of 26 non-expected Top-5 displacement slots** are occupied by the same four `active` `module=worker` memories:

| Displacer | Times in Failed Top-5 | Status / Module | Title |
|---|---:|---|---|
| `295f68a0` | **7×** | `active` / `worker` | Validate execution ownership before settling a reclaimed job |
| `14b5cf17` | **7×** | `active` / `worker` | Do not retry jobs whose successful execution was already committed |
| `7cbcdcf2` | **5×** | `active` / `worker` | Preserve dequeued jobs in a recoverable state for multi-queue workers |
| `6a188a1b` | **2×** | `active` / `worker` | Account for Redis timeout backoff when enforcing max_idle_time |

Because these memories are longer, broadly worded around `"worker"`, `"job"`, `"execution"`, `"failure"`, and `"Redis"`, and carry `active` status + `module_name="worker"`, they systematically crowd out narrower, domain-specific expected memories (`d05558cd`, `fb7b8e22`, `53dc4dbe`, `575f7a7c`, `87635dd7`, `f6d87046`, `3d12742b`, `c0883480`).

### B. Primary Ranking Failures (`semantic_retrieval`, `MRR = 0.6786`)

1. **`rq-semantic-001`** — *"How does RQ isolate failures between job executions?"* (`R@5 = 0.50`, `MRR = 0.25`, `nDCG@5 = 0.2641`)
   - Three `active` `worker` memories (`14b5cf17` @ `0.7295`, `295f68a0` @ `0.7134`, `7cbcdcf2` @ `0.6920`) outranked `bcba0a50` (#4 @ `0.6864`) and pushed `c0883480` out of Top-5.
   - Root cause: lexical/semantic attraction to `"failure"` / `"execution"` outweighed `"isolate"` / `"process isolation"`.

2. **`rq-semantic-007`** — *"How can two scheduling processes end up enqueuing duplicate periodic runs?"* (`R@5 = 1.00`, `MRR = 0.50`, `nDCG@5 = 0.6309`) *(newly exposed by v2 dataset audit)*
   - `e706471b` (*CronScheduler only enqueues scheduled jobs*, `0.6293`) outranked the true answer `3d12742b` (*Verify scheduler lock ownership before renewing its heartbeat*, `0.6027`).
   - Root cause: strong surface similarity to `"periodic"` / `"enqueuing"` / `"scheduled jobs"` masked the missing causal concept (*lock ownership / duplicate scheduling*).

3. **`rq-semantic-002`** — *"How can a slow child task accidentally overwrite results from a replacement worker?"* (`R@5 = 1.00`, `MRR = 0.50`, `nDCG@5 = 0.6309`)
   - `bcba0a50` (*work-horse child process*, `0.5597`) edged out `295f68a0` (*execution ownership before settling reclaimed job*, `0.5592`) by `0.0005`.
   - Root cause: overlap on `"child"` pulled the process-forking memory just above the lease-fencing memory.

4. **`rq-semantic-006`** — *"Why does defining a callable inside `__main__` break distributed execution?"* (`R@5 = 1.00`, `MRR = 0.50`, `nDCG@5 = 0.6309`)
   - `bcba0a50` (`0.5678`) ranked #1 ahead of `87635dd7` (`0.5574`, which explicitly discusses `__main__`).
   - Root cause: English stemming / embedding similarity under-weights literal Python identifier tokens like `__main__`.

### C. Recall Gaps on Broad & Ambiguous Queries

- **`rq-ambig-002`** (`R@5 = 0.40`, `MRR = 0.50`, `nDCG@5 = 0.4198`): *"Why did my job disappear or fail to run?"* missed 3 of 5 expected memories (`f6d87046`, `575f7a7c`, `87635dd7`); `295f68a0` ranked #1 (`0.5868`), while `e706471b` and `bcba0a50` filled slots #4 and #5.
- **`rq-multi-001`..`007`** (`MRR = 1.00`, `R@5 = 0.60–0.75`): Every query nailed #1, but secondary specific memories were consistently bumped by `295f68a0` and `14b5cf17`:
  - `d05558cd` (*`first_seen` cleanup*) missed in `rq-ambig-004`, `rq-multi-002`, and `rq-multi-003` (**3×**).
  - `3d12742b` (*scheduler lock ownership*) missed in `rq-multi-001` and `rq-multi-007` (**2×**).
  - `fb7b8e22` (*rate-limit key collisions*) missed in `rq-multi-005`.
  - `97c72fa3` (*pickle security*) missed in `rq-multi-004`.
  - `53dc4dbe` (*`--burst` mode*) missed in `rq-conceptual-002`.
  - `d4f7e71e` (*queue-order priority*) missed in `rq-conceptual-001`.

### D. Similarity Calibration

Positive Top-1 similarities dip as low as **`0.5216`** (`rq-semantic-004`), **`0.5257`** (`rq-filter-001`), and **`0.5513`** (`rq-conceptual-005`), while negative queries cleanly pass at `min_similarity = 0.75`. A single high global cutoff would drop valid positive results.

## 4. Recommendations

1. **Add a Top-10 → Top-5 cross-encoder / reranking stage (highest impact on `MRR` & `nDCG@5`)**
   - `Hit Rate@5 = 1.0000`, and in 3 of the 4 `semantic_retrieval` ranking errors (`rq-semantic-002`, `rq-semantic-006`, `rq-semantic-007`), the exact right memory is already #2 within `0.0005–0.0266` similarity of #1. A cross-encoder reranker directly resolves causal vs. surface overlap (`rq-semantic-007`, `rq-semantic-001`, `rq-semantic-002`).
2. **Preserve exact code/identifier tokens in hybrid FTS scoring**
   - Treat symbols such as `__main__`, `first_seen`, `result_ttl`, `--with-scheduler`, `--burst`, `BLPOP`, and `WRONGTYPE` as exact unstemmed tokens with boosted weight to lift `rq-semantic-006` and narrow technical lookups (`d05558cd`, `fb7b8e22`).
3. **Mitigate `active` `module=worker` hubness in hybrid scoring**
   - Audit any status/recency/module boosting and vector normalization so broadly worded `worker` memories (`295f68a0`, `14b5cf17`, `7cbcdcf2`) don't dominate 21/26 false-positive slots across unrelated queries. Consider MMR / diversity reranking for broad `multi_memory_retrieval` and `ambiguous_retrieval` queries.
4. **Normalize metadata on `pending` memories and consolidate near-duplicates**
   - All 10 `pending` RQ memories have `service_name = null` and `module_name = null`, which affects metadata-filtered retrieval.
   - `c0883480` and `bcba0a50` both describe the same work-horse process-isolation mechanism; consolidating them avoids splitting Top-K slots (`rq-ambig-001`, `rq-semantic-001`).
5. **Sweep `min_similarity` thresholds (`0.50`–`0.75`)**
   - Measure the precision/recall trade-off on both positive (`min top-1 = 0.5216`) and negative queries before choosing a production default cutoff.
6. **Cache query embeddings during evaluation runs**
   - Average latency (`585 ms`) and `p95` (`623 ms`) are dominated by per-query external embedding calls; caching repeated query embeddings speeds up iteration without altering retrieval behavior.
