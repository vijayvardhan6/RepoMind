# RepoMind Retrieval Evaluation Framework

A lightweight, reproducible evaluation framework for RepoMind's memory retrieval API (`POST /api/v1/memories/search`). It reuses the existing HTTP API contract without duplicating retrieval logic, database connections, or introducing external evaluation platforms.

## Structure

```text
evaluation/
  config.yaml               # API URL, endpoint, defaults, timeout (no secrets)
  datasets/
    schema.py               # Pydantic schema and JSON loader (recursive discovery)
    example_repo.json       # Template dataset with placeholder UUIDs
    rq/                     # Repository-specific golden datasets split by category
      direct_retrieval.json
      semantic_retrieval.json
      conceptual_retrieval.json
      multi_memory_retrieval.json
      ambiguous_retrieval.json
      metadata_filter.json
      hard_negative.json
      negative_retrieval.json
  metrics/
    retrieval.py            # Recall@K, Precision@K, MRR, nDCG@K, Negative Acc, latency
  runners/
    config.py               # YAML config loader
    evaluator.py            # API runner, filter checks, metric aggregation
    reporter.py             # Timestamped JSON writer and terminal summary formatter
    run_eval.py             # CLI entrypoint
  results/                  # Timestamped JSON evaluation reports
  README.md
```

## Quick Start

1. Ensure RepoMind is running and reachable at the URL configured in `evaluation/config.yaml` (default `http://localhost:8000`).
2. Add a repository-specific golden dataset JSON file under `evaluation/datasets/`.
3. Run the evaluation from the repository root:

```bash
# Run all datasets recursively in evaluation/datasets/
python -m evaluation.runners.run_eval

# Run all category datasets for a specific repository
python -m evaluation.runners.run_eval --dataset evaluation/datasets/rq --top-k 5

# Run a single category dataset file
python -m evaluation.runners.run_eval --dataset evaluation/datasets/rq/negative_retrieval.json --top-k 5

# Override repository_id and Top-K
python -m evaluation.runners.run_eval --dataset evaluation/datasets/rq --repository-id rq --top-k 5

# Use a custom config file or skip writing JSON output
python -m evaluation.runners.run_eval --config evaluation/config.yaml --no-save
```

Timestamped JSON reports are saved to `evaluation/results/eval_<dataset_name>_<UTC_timestamp>.json`.

## Configuration (`evaluation/config.yaml`)

| Key | Description | Default |
|---|---|---|
| `api_base_url` | Base URL of the running RepoMind server | `http://localhost:8000` |
| `search_endpoint` | Search API path | `/api/v1/memories/search` |
| `default_top_k` | Default Top-K sent when a query or CLI does not override it | `10` |
| `default_min_similarity` | Default `min_similarity` threshold sent to the search API | `0.0` |
| `dataset_path` | Default JSON file or directory containing datasets | `evaluation/datasets` |
| `results_dir` | Output directory for timestamped JSON reports | `evaluation/results` |
| `timeout_seconds` | HTTP request timeout per query | `30.0` |

Do not store API keys, tokens, or credentials in `config.yaml`.

## Adding a Golden Dataset

Create one JSON file per repository inside `evaluation/datasets/` (for example, `evaluation/datasets/backend_service.json`). Never hardcode memory UUIDs in Python evaluation code.

### Dataset Schema

```json
{
  "dataset_name": "backend_service_v1",
  "repository_id": "acme/backend-service",
  "description": "Curated golden queries for backend-service.",
  "queries": [
    {
      "id": "direct-001",
      "query": "Why do we use pgvector cosine similarity?",
      "category": "direct_retrieval",
      "expected_memory_ids": ["<memory-uuid-1>"],
      "notes": "Direct lookup."
    },
    {
      "id": "semantic-001",
      "query": "How should database pools shut down cleanly?",
      "category": "semantic_retrieval",
      "expected_memory_ids": ["<memory-uuid-2>", "<memory-uuid-3>"],
      "relevance_grades": {
        "<memory-uuid-2>": 3,
        "<memory-uuid-3>": 1
      }
    },
    {
      "id": "filter-001",
      "query": "Active search service decisions",
      "category": "metadata_filter",
      "expected_memory_ids": ["<memory-uuid-1>"],
      "filters": {
        "service_name": "search",
        "memory_type": ["decision"],
        "status": ["active"]
      }
    },
    {
      "id": "neg-001",
      "query": "Quantum blockchain GPU mining parameters",
      "category": "negative_retrieval",
      "expected_memory_ids": [],
      "filters": {
        "min_similarity": 0.7
      }
    }
  ]
}
```

### Supported Categories

- `direct_retrieval`
- `semantic_retrieval`
- `conceptual_retrieval`
- `multi_memory_retrieval`
- `ambiguous_retrieval`
- `metadata_filter`
- `hard_negative`
- `negative_retrieval`

### Supported `filters` Fields

Forwarded directly to `POST /api/v1/memories/search` (`SemanticSearchRequest`):
`service_name`, `module_name`, `memory_type`, `scope`, `status`, `tags`, `min_similarity`.

When `filters` are provided, the runner also checks every returned memory for metadata filter violations and records them in the report.

## Metric Definitions

Positive queries (`expected_memory_ids` non-empty) and negative queries (`category == "negative_retrieval"` or empty `expected_memory_ids`) are evaluated separately. **Negative queries are never counted in Recall@K, Precision@K, MRR, or nDCG@K.**

- **Hit Rate@K**: `1.0` if at least one expected relevant memory appears in `retrieved[:K]`, else `0.0`
- **Recall@K**: `|retrieved[:K] ∩ expected| / |expected|`
- **Precision@K**: `|retrieved[:K] ∩ expected| / K`
- **MRR**: `1 / rank` of the first expected memory in `retrieved[:K]` (1-indexed), else `0.0`
- **nDCG@K**: Discounted Cumulative Gain using `(2^rel - 1) / log2(rank + 1)` normalized by the ideal ordering. Uses `relevance_grades` when provided; otherwise uses binary relevance (`1.0` for expected IDs, `0.0` otherwise).
- **Negative Retrieval Accuracy**: `1.0` if zero memories are returned within Top-K, else `0.0`.
- **False Positive Rate**: `1.0 - negative_accuracy` (fraction of negative queries that returned ≥1 result in Top-K).
- **Average / p95 Latency**: Computed in milliseconds from measured HTTP request durations (`time.perf_counter()`), using linear interpolation for p95.

## Error Handling

If a search API call fails (connection error, timeout, non-2xx HTTP status, or malformed JSON), the runner records the error in that query's result and lists it under `failed_cases` without dropping the test case.

## Reproducibility

Each saved JSON report records:
- `timestamp` (UTC ISO 8601)
- `dataset_name` and `dataset_file`
- `repository_id`
- `top_k`
- `config` snapshot used for the run
- `summary`, `category_metrics`, `latency`, `failed_cases`, and full per-query `results`
