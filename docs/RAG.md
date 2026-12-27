# RepoMind RAG Architecture

RepoMind is a repository-aware engineering memory retrieval system for AI coding assistants. Unlike generic document-chunk RAG pipelines, RepoMind retrieves **curated, lifecycle-governed engineering memories** (constraints, decisions, incidents, pitfalls, patterns, operational knowledge) with strict repository isolation, provenance tracking, hybrid lexical/vector fusion, and optional reranking and diversity selection.

---

## 1. End-to-End Architecture

```mermaid
flowchart TD
    subgraph Write["Ingestion / Write Path"]
        A["Client / API / MCP"] --> B["MemoryService"]
        B --> C["Lifecycle & Provenance Validation"]
        C --> D["PostgreSQL: memories + memory_source_refs"]
        B --> E["build_embedding_text()"]
        E --> F["EmbeddingService (RETRIEVAL_DOCUMENT)"]
        F --> G["pgvector: memory_embeddings (1536d HNSW)"]
    end

    subgraph Read["Retrieval / Read Path"]
        Q["User / Agent Query"] --> QA["analyze_query()"]
        QA --> QE["EmbeddingService (RETRIEVAL_QUERY)"]
        QA --> TS["English FTS + Simple Unstemmed FTS + Exact Identifiers"]
        QE --> VS["pgvector HNSW Cosine Search"]
        VS --> POOL["Candidate Pool (strict repo + metadata + status filters)"]
        TS --> POOL
        POOL --> FUSE["Hybrid Fusion (RRF or Weighted)"]
        FUSE --> RR["Optional Reranker (Top-N → Top-K)"]
        RR --> MMR["Optional MMR Diversity Selection"]
        MMR --> OUT["SemanticSearchResponse + related_memories"]
    end
```

---

## 2. Data Model & Storage Layer

Defined in [src/repomind/models/memory.py](src/repomind/models/memory.py) and managed via Alembic migrations:

| Table | Purpose | Key Indexes |
|---|---|---|
| `memories` | Canonical engineering memory records (`repository_id`, `service_name`, `module_name`, `title`, `content`, `memory_type`, `scope`, `status`, `confidence`, `tags`, `scope_paths`, `supersedes_memory_id`, `extra_metadata`). | `(repository_id, status, memory_type)`, `(repository_id, scope, service_name, module_name)`, GIN on `tags`, GIN on `scope_paths`, `created_at DESC` |
| `memory_source_refs` | Provenance links (`pull_request`, `commit`, `issue`, `incident`, `document`) attaching evidence to each memory. | `memory_id`, `commit_sha`, `external_id` |
| `memory_embeddings` | Decoupled vector store supporting multiple `(memory_id, embedding_model)` entries for safe model migrations. | HNSW cosine index (`m=16, ef_construction=64`), `(status, embedding_model)` |
| `memory_feedback` | Quality feedback records reported via API/MCP without mutating canonical memories. | `memory_id`, `(repository_id, memory_id)` |

---

## 3. Indexing & Embedding Pipeline

Implemented in [src/repomind/services/embedding_service.py](src/repomind/services/embedding_service.py) and [src/repomind/embeddings/](src/repomind/embeddings/):

- **Default Model**: Google GenAI `gemini-embedding-001` (`1536` dimensions).
- **Task-Specific Asymmetric Embeddings**:
  - Documents use `RETRIEVAL_DOCUMENT`.
  - Queries use `RETRIEVAL_QUERY`.
- **Canonical Embedding Text** (`build_embedding_text()`):
  ```text
  Title: <title>
  Type: <memory_type>
  Tags: <comma-separated tags>
  References: <comma-separated source references>

  <content>
  ```
- **Content Hashing**: SHA-256 hash avoids redundant re-embedding on metadata-only updates.
- **Resilience**: Embedding failures store `status='failed'` and `error_message` on `memory_embeddings` without losing the canonical memory record.

---

## 4. Retrieval Pipeline

Orchestrated by [SemanticSearchService](src/repomind/services/search_service.py) and executed in [MemoryRepository](src/repomind/repositories/memory_repo.py):

### Step 1: Query Analysis ([query_analysis.py](src/repomind/services/query_analysis.py))
No LLM-based query expansion is used. Deterministic analysis extracts:
- **Keywords**: Lowercased content tokens excluding stopwords.
- **Historical Intent**: Detects origin/rationale phrasing (`why`, `rationale`, `instead of`, `PR`) and issue/limitation phrasing (`incident`, `pitfall`, `limitation`, `failure`).
- **External References**: PR/issue numbers (`#2526`, `PR-2526`, `issue 2598`).
- **Exact Technical Identifiers**: Preserves tokens without English stemming via `extract_technical_identifiers()`:
  - CLI flags: `--burst`, `--with-scheduler`
  - Dunder / snake_case: `__main__`, `first_seen`, `result_ttl`, `max_idle_time`
  - Uppercase commands / errors: `BLPOP`, `WRONGTYPE`
  - CamelCase symbols: `CronScheduler`, `NoSuchJobError`, `SimpleWorker`

### Step 2: Candidate Generation & Filtering ([memory_repo.py](src/repomind/repositories/memory_repo.py))
All SQL filters are strictly enforced before ranking:
- **Tenant Isolation**: `repository_id` match + `status = 'ready'` embedding matching active `(provider, model)`.
- **Lifecycle Filtering**: Excludes `rejected`, `deprecated`, and (unless historical intent or explicit `status` filter) `superseded` memories.
- **Metadata Filters**: `service_name`, `module_name`, `memory_type`, `scope`, `tags` overlap.
- **Similarity Floor**: Vector query applies `cosine_distance <= (1.0 - min_similarity)`.
- **Hybrid Candidate Channels**:
  1. `pgvector` HNSW cosine similarity search (top `max(effective_limit * 5, 50)` up to 200).
  2. When `min_similarity == 0.0`, supplemented with lexical matches from:
     - PostgreSQL `english` FTS (`to_tsvector('english', ...)` + `ts_rank_cd`)
     - PostgreSQL `simple` unstemmed FTS (`to_tsvector('simple', ...)` + `ts_rank_cd`)
     - Case-insensitive literal `ILIKE` matching on extracted technical identifiers
     - Provenance `external_id` matches

### Step 3: Hybrid Fusion ([ranking.py](src/repomind/services/ranking.py))
Configurable via `REPOMIND_RETRIEVAL_STRATEGY`:
- **`hybrid_rrf` (default)**: Reciprocal Rank Fusion over four rank lists (`vector`, `fts_english`, `fts_simple`, `exact_identifier`) blended with calibrated cosine similarity, corpus-IDF-weighted tag overlap, intent/provenance alignment, and optional hubness penalty:
  $$\text{RRF}(d) = \sum_{c \in \text{channels}} \frac{w_c}{k + \text{rank}_c(d)} \quad (k = 60)$$
- **`hybrid_weighted` (legacy)**: Direct linear combination (`_score_candidate`) retained for backward compatibility and A/B comparison.

### Step 4: Optional Reranking (Top-N → Top-K)
When `REPOMIND_RERANK_ENABLED=true`, RepoMind fetches `max(top_k, rerank_candidate_k)` candidates (default `10`) and reranks down to `top_k`:
- **`lexical`**: Zero-dependency tie-breaker combining pool-IDF keyword coverage, title coverage, and exact identifier matches.
- **`cross_encoder`**: Neural cross-encoder via `sentence-transformers` (default model: `cross-encoder/ms-marco-MiniLM-L-6-v2`).

### Step 5: Optional MMR Diversity Selection
When `REPOMIND_MMR_ENABLED=true`, Maximal Marginal Relevance selects up to `top_k` diverse memories from `mmr_candidate_k` (default `15`) using title+tag Jaccard similarity while always keeping rank #1 fixed:
$$\text{MMR}(d_i) = \lambda \cdot \text{rel}(d_i) - (1 - \lambda) \cdot \max_{d_j \in S} \text{sim}(d_i, d_j)$$

### Step 6: Related Memory Discovery
After selecting primary results, `find_related_memories()` surfaces up to `min(top_k, 5)` additional context memories linked via supersession edges, shared tags (excluding repo name), `module_name`, or `scope_paths`.

---

## 5. Configuration Reference

All settings in [src/repomind/core/config.py](src/repomind/core/config.py) are overridden with the `REPOMIND_` prefix:

| Setting | Default | Description |
|---|---|---|
| `REPOMIND_RETRIEVAL_STRATEGY` | `hybrid_rrf` | `hybrid_rrf` or `hybrid_weighted` |
| `REPOMIND_RETRIEVAL_RRF_K` | `60` | RRF smoothing constant `k` |
| `REPOMIND_RETRIEVAL_VECTOR_WEIGHT` | `1.0` | Vector channel weight in RRF |
| `REPOMIND_RETRIEVAL_FTS_WEIGHT` | `0.7` | English FTS channel weight in RRF |
| `REPOMIND_RETRIEVAL_SIMPLE_FTS_WEIGHT` | `0.8` | Unstemmed `simple` FTS channel weight in RRF |
| `REPOMIND_RETRIEVAL_EXACT_IDENT_WEIGHT` | `1.2` | Exact technical identifier channel weight in RRF |
| `REPOMIND_RETRIEVAL_HUBNESS_PENALTY` | `0.0` | Optional dampening for long/generic hub memories |
| `REPOMIND_RERANK_ENABLED` | `false` | Enable second-stage Top-N → Top-K reranking |
| `REPOMIND_RERANK_BACKEND` | `none` | `none`, `lexical`, or `cross_encoder` |
| `REPOMIND_RERANK_CANDIDATE_K` | `10` | Candidate pool size fed into reranker |
| `REPOMIND_RERANK_MODEL` | `cross-encoder/ms-marco-MiniLM-L-6-v2` | Cross-encoder model name |
| `REPOMIND_MMR_ENABLED` | `false` | Enable MMR diversity selection |
| `REPOMIND_MMR_LAMBDA` | `0.75` | Relevance vs. diversity balance (`1.0` = pure relevance) |
| `REPOMIND_MMR_CANDIDATE_K` | `15` | Candidate pool size fed into MMR |

---

## 6. Evaluation Framework

Located in [evaluation/](file:///c:/Vijay_Projects/RepoMind/evaluation):
- **Golden Datasets**: [evaluation/datasets/rq/](file:///c:/Vijay_Projects/RepoMind/evaluation/datasets/rq) (45 queries across 8 categories: `direct_retrieval`, `semantic_retrieval`, `conceptual_retrieval`, `multi_memory_retrieval`, `ambiguous_retrieval`, `hard_negative`, `metadata_filter`, `negative_retrieval`).
- **Metrics** ([evaluation/metrics/retrieval.py](file:///c:/Vijay_Projects/RepoMind/evaluation/metrics/retrieval.py)): Hit Rate@K, Recall@K, Precision@K, MRR, nDCG@K (graded 1–3), Negative Accuracy, False Positive Rate, filter violations, and latency (avg / p95).
- **Embedding Cache** ([evaluation/runners/embedding_cache.py](file:///c:/Vijay_Projects/RepoMind/evaluation/runners/embedding_cache.py)): Persistent JSON cache keyed by provider/model/dimensions/task/text to eliminate repeated embedding API calls during iteration.

### Latest RQ Benchmark (`rq_golden_v2`, `top_k=5`)

| Variant | HR@5 | R@5 | P@5 | MRR | nDCG@5 | Neg Acc | FPR |
|---|---:|---:|---:|---:|---:|---:|---:|
| Baseline (`hybrid_weighted`) | 1.0000 | 0.8987 | 0.3744 | 0.9295 | 0.8973 | 1.0000 | 0.0000 |
| P0 (`hybrid_rrf` + exact idents) | 1.0000 | 0.8987 | 0.3744 | **0.9551** | **0.9113** | 1.0000 | 0.0000 |
| P1 (`hybrid_rrf` + `lexical` rerank) | 1.0000 | 0.8838 | 0.3641 | **0.9744** | **0.9117** | 1.0000 | 0.0000 |

---

## 7. Known Limitations & Design Trade-offs

- **Compressed Embedding Space**: Under `gemini-embedding-001`, RQ query-memory cosine similarities cluster tightly around `0.65` (range `0.52–0.81`), and negative queries can still hit `0.60–0.73`. A single global `min_similarity` threshold cannot cleanly separate all positives from negatives.
- **No Unprompted Deletion/Merging**: Near-duplicate memories (e.g. `c0883480` and `bcba0a50`, cosine similarity `0.9440`) are preserved for explicit human review via lifecycle supersession.
- **No FTS GIN Index Yet**: `to_tsvector()` expressions are evaluated dynamically at query time; for large repositories (thousands+ memories), add stored generated `tsvector` columns with GIN indexes.
