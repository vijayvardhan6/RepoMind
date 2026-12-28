# RepoMind

**A persistent, repository-scoped engineering memory layer for AI coding assistants.**

RepoMind captures verified engineering knowledge—architectural decisions, constraints, incidents, pitfalls, patterns, dependencies, and operational notes—stores it with provenance and lifecycle tracking in PostgreSQL + `pgvector`, and serves relevant context to AI coding agents over a REST API and Model Context Protocol (MCP) server.

---

## Table of Contents

- [What is RepoMind?](#what-is-repomind)
- [The Problem](#the-problem)
- [The Solution](#the-solution)
- [Before vs. After RepoMind](#before-vs-after-repomind)
- [Key Features](#key-features)
- [Architecture](#architecture)
- [How It Works](#how-it-works)
- [Practical Examples](#practical-examples)
- [Tech Stack](#tech-stack)
- [Getting Started](#getting-started)
- [Evaluation & Benchmarks](#evaluation--benchmarks)
- [Current Limitations](#current-limitations)
- [Configuration](#configuration)
- [Roadmap](#roadmap)
- [Documentation](#documentation)

---

## What is RepoMind?

AI coding assistants are effective at reading the current state of a codebase, tracing call paths, and generating edits. What they do not retain across sessions is the **engineering history behind the code**—why a constraint exists, what previously broke in production, or which alternatives were already tried and rejected.

RepoMind acts as an assistant-independent memory backend that complements code search and IDE context:

- **Canonical records, not raw document chunks:** Knowledge is stored as structured, typed memories in PostgreSQL, with vector embeddings serving strictly as a retrieval index.
- **Evidence over guesses:** Active memories require source references (PRs, commits, issues, incidents, documents, or manual notes).
- **Lifecycle-aware retrieval:** Decisions evolve over time. Superseded, deprecated, and rejected memories are preserved for traceability without polluting default search results.
- **Standard agent interface:** Coding assistants (GitHub Copilot in VS Code, Claude Code, Cursor, or any MCP-compatible client) query RepoMind selectively via MCP tools.

---

## The Problem

AI coding agents are built around the current repository state and whatever context is available inside a single session. They can read the code as it exists today, but source code alone does not explain *why* an implementation looks the way it does, what alternatives were ruled out, or which constraints future changes must preserve.

Across sessions, important repository-specific knowledge—decisions, constraints, implementation reasoning, and lessons learned—either disappears when a session ends or stays scattered across developer notes, discussions, PRs, incidents, and ADRs. As a result, agents working in a familiar codebase can:

- Repeat mistakes that were already diagnosed and fixed in earlier work
- Violate existing constraints or compatibility requirements that are not obvious from local code
- Propose changes that conflict with the reasoning behind the current implementation

To stay reliable over time, this knowledge needs to be captured as structured, maintainable memories tied to the repository and retrieved selectively through MCP when a coding agent actually needs it.

---

## The Solution

RepoMind separates **canonical engineering knowledge** from **retrieval indexing**:

1. **Capture & Structure** — Store typed records (`decision`, `constraint`, `incident`, `pattern`, `pitfall`, `dependency`, `operational_knowledge`) scoped to a `repository_id`, and optionally to a `service_name`, `module_name`, `scope_paths`, and `tags`.
2. **Track Provenance & Lifecycle** — Attach `source_references` to every record and enforce an explicit state machine (`pending`, `active`, `superseded`, `deprecated`, `rejected`) so unverified drafts and outdated decisions do not silently surface as trusted guidance.
3. **Index for Hybrid Search** — Generate asymmetric 1536-dimensional `gemini-embedding-001` embeddings (`RETRIEVAL_DOCUMENT` / `RETRIEVAL_QUERY`) stored in a decoupled `memory_embeddings` table alongside SHA-256 content hashes.
4. **Retrieve with Precision** — Combine `pgvector` HNSW cosine search with PostgreSQL `english` FTS, unstemmed `simple` FTS, exact technical identifier matching, and provenance `external_id` lookup via Reciprocal Rank Fusion (RRF), with optional reranking and MMR diversity selection.
5. **Serve via REST & MCP** — Expose full CRUD/lifecycle management over FastAPI and read/feedback tools (`search_memories`, `get_memory`, `get_related_memories`, `report_memory_feedback`) over MCP.

---

## Before vs. After RepoMind

Without persistent memory, a coding agent starts each session from the current files and whatever fits in the conversation window. With RepoMind connected over MCP, the agent can query repository-scoped engineering context before proposing or making changes—it still remains responsible for reading the code, verifying assumptions, and implementing the edit.

| Area | Without RepoMind | With RepoMind |
| --- | --- | --- |
| **Historical decisions** | Relies only on what is visible in current code or local docs; rationale from past sessions is often missing. | Queries active `decision` memories with `search_memories` and inspects linked `source_references` via `get_memory`. |
| **Implementation constraints** | May treat compatibility logic or defensive checks as dead code and remove them. | Surfaces active `constraint` and `dependency` records scoped to the repository, service, or module before refactoring. |
| **Known pitfalls** | Can reintroduce issues or repeat approaches that already failed in earlier work. | Retrieves `pitfall` and `incident` memories (including exact symbols like `--burst`, `__main__`, or error codes). |
| **Debugging context** | Starts investigation from scratch using only current logs and source files. | Checks `operational_knowledge` and uses `get_related_memories` to surface adjacent context linked by tags, module, or supersession. |

### Real Scenario (via RepoMind MCP)

Using the live `repomind` MCP server over `stdio`, consider the following task on the `rq` repository:

> *"Simplify the scheduler heartbeat renewal loop that extends the Redis lock."*

- **Before (without RepoMind):** The agent reads the heartbeat code and sees a Redis lock renewal call. Without repository history, it may refactor the loop without verifying lock ownership, risking duplicate job scheduling when a paused or delayed scheduler renews a lock that another instance has already acquired.
- **After (with RepoMind via MCP):** Before editing, the agent queries `search_memories` for `repository_id: "rq"` and can inspect the full record with `get_memory`:
  ```json
  {
    "tool": "get_memory",
    "arguments": {
      "memory_id": "3d12742b-aa91-456d-9aae-32b800f3c372",
      "repository_id": "rq"
    }
  }
  ```
  Actual MCP response (from the local `rq` memory store):
  ```json
  {
    "id": "3d12742b-aa91-456d-9aae-32b800f3c372",
    "repository_id": "rq",
    "service_name": "rq",
    "module_name": "scheduler",
    "title": "Verify scheduler lock ownership before renewing its heartbeat",
    "content": "RQ scheduler instances use Redis locks to prevent multiple schedulers from processing the same queue simultaneously. A scheduler may experience delays or network instability, allowing its lock to expire and another scheduler to acquire it. The original scheduler must verify that it still owns the lock before renewing its expiration. Otherwise, multiple scheduler instances may believe they own the same queue and schedule duplicate jobs. Use a unique ownership token and verify ownership during heartbeat renewal.",
    "memory_type": "constraint",
    "scope": "repository",
    "status": "active",
    "confidence": 0.98,
    "tags": ["rq", "redis", "scheduler", "distributed-lock", "heartbeat", "duplicate-jobs", "concurrency"],
    "source_references": [
      {
        "ref_type": "issue",
        "external_id": "2338",
        "url": "https://github.com/rq/rq/issues/2338"
      }
    ]
  }
  ```
  The agent sees the active constraint and its linked issue (`#2338`) before editing, so it preserves the unique ownership-token check during heartbeat renewal. It can also call `get_related_memories` for adjacent scheduler constraints, or flag outdated records non-destructively via `report_memory_feedback` (`feedback_type: "stale"`).

---

## Key Features

- **Repository-Scoped Isolation:** Every query and mutation requires a `repository_id` enforced in SQL `WHERE` clauses. The MCP server can also be pinned to a single workspace via `REPOMIND_MCP_REPOSITORY_ID`.
- **Canonical Schema with Normalized Provenance:** Four PostgreSQL tables (`memories`, `memory_source_refs`, `memory_embeddings`, `memory_feedback`) managed via async Alembic migrations.
- **Lifecycle State Machine & Atomic Supersession:** Enforces allowed transitions (`pending → active | rejected`, `active → deprecated`, `deprecated → active`), requires provenance for `active` memories, soft-archives on `DELETE`, and atomically links replacements via `supersedes_memory_id`.
- **Content-Hash-Aware Embedding Pipeline:** Uses Google GenAI `gemini-embedding-001` (1536d) with asymmetric document/query task types. Skips re-embedding on metadata-only edits and stores `status: "failed"` on provider errors without losing the canonical memory record.
- **Hybrid RRF Retrieval (`hybrid_rrf`):** Default four-channel Reciprocal Rank Fusion blending `pgvector` cosine similarity, `english` full-text search, unstemmed `simple` full-text search, and exact `ILIKE` matching on technical identifiers (`--burst`, `__main__`, `BLPOP`, `CronScheduler`, etc.). Legacy `hybrid_weighted` scoring is retained for A/B comparison.
- **Deterministic Query Analysis:** Extracts keywords, historical/rationale intent, issue/incident intent, PR/issue references (`#2526`, `PR-2526`), and exact technical symbols without LLM query expansion.
- **Optional Reranking & Diversity Selection:** Supports Top-N → Top-K reranking (`lexical` or `cross_encoder` via `sentence-transformers`) and Maximal Marginal Relevance (MMR) diversity selection.
- **Related Memory Discovery:** Returns up to `min(top_k, 5)` adjacent memories linked via supersession edges, shared tags, `module_name`, or `scope_paths`.
- **MCP Server Integration:** Built with the official Python `mcp` SDK (`repomind-mcp` / `python -m repomind.mcp`), supporting `stdio` (default) and optional `streamable-http` transport.
- **Non-Destructive Agent Feedback:** `report_memory_feedback` logs `stale`, `irrelevant`, `incorrect`, or `conflicting` signals without letting agents mutate or delete canonical memories.
- **Reproducible Evaluation Framework:** Built-in CLI evaluator (`evaluation/`) supporting golden datasets, Hit Rate@K, Recall@K, Precision@K, MRR, nDCG@K, Negative Accuracy, False Positive Rate, filter-violation checks, latency percentiles, and persistent embedding caching.

---

## Architecture

```mermaid
flowchart TB
    subgraph Clients["Clients & AI Coding Assistants"]
        HTTP["REST Client / curl / Swagger UI"]
        AGENT["Copilot / Claude Code / Cursor"]
    end

    subgraph Interfaces["Interface Layer"]
        API["FastAPI REST API\n(/api/v1/...)"]
        MCP["MCP Server\n(repomind-mcp, stdio / streamable-http)"]
    end

    subgraph Services["Service Layer"]
        MS["MemoryService\n(CRUD, lifecycle, supersession)"]
        SS["SemanticSearchService\n(orchestration & related memories)"]
        QA["query_analysis\n(intent, refs, exact identifiers)"]
        ES["EmbeddingService\n(hashing, RETRIEVAL_DOCUMENT / QUERY)"]
        RK["Hybrid Ranking\n(RRF / weighted, optional rerank & MMR)"]
    end

    subgraph Providers["External / ML Providers"]
        GENAI["Google GenAI\n(gemini-embedding-001, 1536d)"]
        CE["Optional Cross-Encoder\n(sentence-transformers)"]
    end

    subgraph Storage["PostgreSQL 16+ with pgvector"]
        MEM[("memories\n(canonical records)")]
        REF[("memory_source_refs\n(provenance)")]
        EMB[("memory_embeddings\n(VECTOR(1536) HNSW)")]
        FB[("memory_feedback\n(quality signals)")]
    end

    HTTP --> API
    AGENT <--> MCP

    API --> MS
    API --> SS
    MCP --> SS
    MCP --> MS

    MS --> ES
    MS --> MEM
    MS --> REF
    MS --> EMB
    MS --> FB

    SS --> QA
    SS --> ES
    SS --> MEM
    SS --> EMB
    SS --> REF
    SS --> RK

    ES --> GENAI
    RK -.-> CE
```

---

## How It Works

### 1. Memory Lifecycle

Every memory record moves through an explicit state machine managed by `src/repomind/services/lifecycle.py`:

```mermaid
stateDiagram-v2
    [*] --> pending : Create draft (provenance optional)
    [*] --> active : Create trusted (provenance required)
    pending --> active : Approve / transition (provenance required)
    pending --> rejected : Reject / archive
    active --> deprecated : Deprecate / archive
    deprecated --> active : Restore
    active --> superseded : Atomic supersede (linked replacement)
    rejected --> [*]
    superseded --> [*]
```

- **Default retrieval excludes** `rejected`, `deprecated`, and (unless historical intent or an explicit `status` filter is provided) `superseded` memories.
- **`DELETE` is non-destructive:** It soft-archives memories via lifecycle transitions (`active → deprecated`, `pending → rejected`) to preserve historical evidence.
- **Supersession is atomic:** `POST .../supersede` marks the existing `active` memory as `superseded` and creates the new `active` replacement linked via `supersedes_memory_id` in one transaction.

### 2. Write / Ingestion Flow

1. A client submits a memory to `POST /api/v1/repositories/{repository_id}/memories`.
2. RepoMind validates `repository_id`, `scope`, `confidence` (`0.0`–`1.0`), and provenance (`>= 1` entry in `source_references` if `status` is `active`).
3. RepoMind constructs canonical embedding text from `title`, `memory_type`, `tags`, `source_references`, and `content`, then computes its SHA-256 hash.
4. `EmbeddingService` calls Google GenAI (`RETRIEVAL_DOCUMENT`) and stores the 1536d vector in `memory_embeddings` with `status: "ready"` (or `status: "failed"` with `error_message` if the API is unavailable).
5. On `PATCH`, embeddings are regenerated **only** when the embedded content hash changes; metadata-only edits skip the embedding call.

### 3. Read / Retrieval Flow (API & MCP)

```mermaid
sequenceDiagram
    participant Agent as Coding Assistant
    participant MCP as RepoMind MCP
    participant Search as SemanticSearchService
    participant DB as PostgreSQL + pgvector

    Agent->>MCP: search_memories(query, repository_id, filters)
    MCP->>Search: Execute repository-scoped search
    Search->>Search: Analyze query (keywords, intent, exact identifiers)
    Search->>Search: Embed query (RETRIEVAL_QUERY)
    Search->>DB: HNSW cosine search + FTS (english/simple) + exact ILIKE
    DB-->>Search: Filtered candidate pool (strict repo, status & metadata)
    Search->>Search: Hybrid RRF fusion + optional rerank + optional MMR
    Search->>DB: Find related memories (supersession, tags, module, paths)
    DB-->>Search: Adjacent context memories
    Search-->>MCP: Ranked results + similarity scores + source_references
    MCP-->>Agent: Grounded engineering context
```

---

## Practical Examples

### Example 1: Preserving API Compatibility Before a Refactor

**Engineering question:**
> "Can we remove the legacy `status_code` field from the payment webhook response?"

**Stored memory (`constraint`, `status: active`):**
```json
{
  "title": "Retain legacy payment response format",
  "content": "External webhook consumers still parse the v1 status_code field. Keep the legacy response envelope until Q3 migration finishes.",
  "memory_type": "constraint",
  "scope": "repository",
  "service_name": "payment",
  "module_name": "checkout",
  "tags": ["payments", "api-compat"],
  "confidence": 0.95,
  "source_references": [
    {
      "ref_type": "pull_request",
      "external_id": "PR-412",
      "url": "https://github.com/acme/payment-service/pull/412"
    }
  ]
}
```

**Why it helps:** Instead of treating the legacy envelope as dead code based only on local references, the agent sees the active constraint and its PR provenance before proposing a breaking change.

### Example 2: Exact Technical Identifiers (`first_seen`) & Failure Modes

**Engineering question:**
> "Why do we need to delete `first_seen` metadata when a job leaves the intermediate queue?"

**Stored memory (`constraint`, `status: active`):**
```json
{
  "title": "Delete first_seen metadata when jobs leave the intermediate queue",
  "content": "RQ's IntermediateQueue uses a first_seen timestamp to identify jobs that remain stuck in the intermediate queue. This metadata must be deleted when a job leaves the intermediate queue. If the first_seen key survives after removal, a later dequeue of the same job ID can be incorrectly classified as an already-stuck job. Concurrent worker maintenance operations can then requeue the same job multiple times, consume additional retries, or mark a currently executing job as failed. Cleanup of intermediate queue entries must also clean up their associated first_seen metadata.",
  "memory_type": "constraint",
  "scope": "repository",
  "service_name": "rq",
  "module_name": "intermediate_queue",
  "tags": ["rq", "redis", "intermediate-queue", "cleanup", "stale-metadata", "retry", "concurrency"],
  "confidence": 0.99,
  "source_references": [
    {
      "ref_type": "issue",
      "external_id": "2610",
      "url": "https://github.com/rq/rq/issues/2610"
    }
  ]
}
```

**Why it helps:** Standard English stemming and pure dense embeddings can under-weight literal symbols like `first_seen`. RepoMind's deterministic `query_analysis` extracts exact technical identifiers and matches them via unstemmed `simple` FTS and `ILIKE` alongside `pgvector` similarity—surfacing this constraint and its issue reference before a cleanup change drops the metadata deletion.

---

## Tech Stack

| Component | Technology | Role |
| --- | --- | --- |
| API Framework | **FastAPI** + **Uvicorn** | Async REST API, dependency injection, OpenAPI/Swagger docs |
| Validation & Config | **Pydantic v2** + **pydantic-settings** | Strict request/response schemas and `REPOMIND_*` env configuration |
| Database | **PostgreSQL 16+** | Canonical memory records, metadata filters, FTS (`english` / `simple`), provenance |
| Vector Search | **pgvector** (HNSW cosine index) | 1536-dimensional approximate nearest-neighbor semantic search |
| ORM & Migrations | **SQLAlchemy 2.0 (`asyncpg`)** + **Alembic** | Async database access and versioned schema migrations |
| Embeddings | **Google GenAI (`google-genai`)** | `gemini-embedding-001` asymmetric document/query embeddings |
| Reranking (Optional) | **sentence-transformers** | Optional neural cross-encoder Top-N → Top-K reranking |
| Agent Protocol | **MCP Python SDK (`mcp`)** | `repomind-mcp` server exposing tools over `stdio` / `streamable-http` |
| Testing & Linting | **pytest**, **pytest-asyncio**, **httpx**, **Ruff** | Unit, API contract, and DB/pgvector integration tests + linting |

---

## Getting Started

### Prerequisites

- **Python 3.12+**
- **PostgreSQL 16+ with `pgvector`** (local install or Docker Compose via `docker-compose.yml`)
- **Google Gemini API Key** for `gemini-embedding-001` embeddings (optional if only running unit tests or health checks)

### 1. Create and Activate a Virtual Environment

**Windows (PowerShell):**
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 2. Install Dependencies

Using `pip`:
```bash
pip install -r requirements-dev.txt
pip install -e .
```

Or using `uv`:
```bash
uv pip install -e ".[dev]"
```

For runtime-only installs:
```bash
pip install -r requirements.txt
pip install .
```

### 3. Configure Environment Variables

Copy `.env.example` to `.env`:

**Windows (PowerShell):**
```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**
```bash
cp .env.example .env
```

Set your database URL and Google GenAI API key in `.env`:
```dotenv
REPOMIND_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/repomind
REPOMIND_GOOGLE_API_KEY=your-google-genai-api-key
```

### 4. Start PostgreSQL and the API Server

Start Docker Postgres (skip if using an existing local PostgreSQL instance with `pgvector`):
```bash
docker compose up -d postgres
```

Run the API server:
```bash
uvicorn repomind.main:app --reload
```

With `REPOMIND_AUTO_MIGRATE=true` (the default), startup automatically creates the target database if it does not exist and runs `alembic upgrade head` to enable `pgvector` and create or update all tables and indexes.

Verify the server:
- Liveness: `http://localhost:8000/health`
- Readiness (checks Postgres + `pgvector`): `http://localhost:8000/ready`
- Swagger UI: `http://localhost:8000/docs`
- OpenAPI JSON: `http://localhost:8000/openapi.json`

### 5. Create & Search a Memory

**Create an active memory:**
```bash
curl -X POST "http://localhost:8000/api/v1/repositories/payment-service/memories" \
  -H "Content-Type: application/json" \
  -d '{
    "title": "Retain legacy payment response format",
    "content": "External webhook consumers still parse the v1 status_code field. Keep the legacy response envelope until Q3 migration finishes.",
    "memory_type": "constraint",
    "scope": "repository",
    "status": "active",
    "service_name": "payment",
    "module_name": "checkout",
    "tags": ["payments", "api-compat"],
    "confidence": 0.95,
    "source_references": [
      {
        "ref_type": "pull_request",
        "external_id": "PR-412",
        "url": "https://github.com/acme/payment-service/pull/412"
      }
    ],
    "created_by": "alice@acme.dev"
  }'
```

**Run semantic/hybrid search:**
```bash
curl -X POST "http://localhost:8000/api/v1/memories/search" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "Why are we retaining the legacy payment response format?",
    "repository_id": "payment-service",
    "service_name": "payment",
    "top_k": 5,
    "min_similarity": 0.5
  }'
```

### 6. Connect the MCP Server

Start manually over `stdio` (default):
```bash
python -m repomind.mcp
# or
repomind-mcp
```

**GitHub Copilot (VS Code)** — add `.vscode/mcp.json` to your target repository:
```json
{
  "servers": {
    "repomind": {
      "type": "stdio",
      "command": "/path/to/RepoMind/.venv/bin/python",
      "args": ["-m", "repomind.mcp"],
      "env": {
        "REPOMIND_DATABASE_URL": "postgresql+asyncpg://postgres:postgres@localhost:5432/repomind",
        "REPOMIND_GOOGLE_API_KEY": "${env:REPOMIND_GOOGLE_API_KEY}",
        "REPOMIND_MCP_REPOSITORY_ID": "payment-service"
      }
    }
  }
}
```
> On Windows, point `command` to `C:\\path\\to\\RepoMind\\.venv\\Scripts\\python.exe`.

**Claude Code:**
```bash
claude mcp add repomind \
  -e REPOMIND_DATABASE_URL="postgresql+asyncpg://postgres:postgres@localhost:5432/repomind" \
  -e REPOMIND_GOOGLE_API_KEY="your-google-genai-api-key" \
  -e REPOMIND_MCP_REPOSITORY_ID="payment-service" \
  -- /path/to/RepoMind/.venv/bin/python -m repomind.mcp
```

Verify registered tools:
```bash
python -c "import asyncio; from repomind.mcp import create_mcp_server; print([t.name for t in asyncio.run(create_mcp_server().list_tools())])"
# Expected: ['search_memories', 'get_memory', 'get_related_memories', 'report_memory_feedback']
```

### 7. REST API Endpoints

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | Liveness probe |
| `GET` | `/ready` | Readiness probe (checks PostgreSQL + `pgvector`) |
| `POST` | `/api/v1/repositories/{repository_id}/memories` | Create a memory (`pending` or `active`) |
| `GET` | `/api/v1/repositories/{repository_id}/memories` | List memories with pagination and metadata filters |
| `GET` | `/api/v1/repositories/{repository_id}/memories/{memory_id}` | Retrieve a memory by ID |
| `PATCH` | `/api/v1/repositories/{repository_id}/memories/{memory_id}` | Partially update a mutable memory |
| `DELETE` | `/api/v1/repositories/{repository_id}/memories/{memory_id}` | Soft-archive via lifecycle transition |
| `POST` | `/api/v1/repositories/{repository_id}/memories/{memory_id}/transition` | Transition lifecycle status |
| `POST` | `/api/v1/repositories/{repository_id}/memories/{memory_id}/supersede` | Atomically supersede an `active` memory |
| `POST` | `/api/v1/memories/search` | Hybrid semantic/lexical search |

### 8. Run Tests & Linter

```bash
# Unit & API contract tests (DB integration tests skip automatically if Postgres is unavailable)
pytest

# Full suite including live PostgreSQL + pgvector integration tests
docker compose up -d postgres
alembic upgrade head
pytest -v

# Lint
ruff check src tests
```

---

## Evaluation & Benchmarks

RepoMind includes a reproducible HTTP-based evaluation framework in [`evaluation/`](evaluation/README.md) with 45 curated queries across 8 categories for the `rq` golden dataset (`direct_retrieval`, `semantic_retrieval`, `conceptual_retrieval`, `multi_memory_retrieval`, `ambiguous_retrieval`, `hard_negative`, `metadata_filter`, `negative_retrieval`).

Run an evaluation against a running server:
```bash
python -m evaluation.runners.run_eval --dataset evaluation/datasets/rq --top-k 5
```

Latest reported `rq_golden_v2` results (`top_k=5`, from [`docs/RAG.md`](docs/RAG.md)):

| Variant | HR@5 | R@5 | P@5 | MRR | nDCG@5 | Neg Acc | FPR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline (`hybrid_weighted`) | 1.0000 | 0.8987 | 0.3744 | 0.9295 | 0.8973 | 1.0000 | 0.0000 |
| `hybrid_rrf` + exact identifiers | 1.0000 | 0.8987 | 0.3744 | **0.9551** | **0.9113** | 1.0000 | 0.0000 |
| `hybrid_rrf` + `lexical` rerank | 1.0000 | 0.8838 | 0.3641 | **0.9744** | **0.9117** | 1.0000 | 0.0000 |

### Why Precision@5 Can Look Low

`Precision@5` is bounded by both the number of expected relevant memories for a query and the fixed number of retrieved candidates (`K = 5`). Because many repository queries only have 1–2 relevant memories, returning all 5 candidates caps the maximum achievable precision even when every relevant memory is found.

For example, if **2** memories are relevant and **5** are retrieved with both relevant memories present:

- **Precision@5** = `2 / 5` = **0.40**
- **Recall@5** = `2 / 2` = **1.00**

A relatively low `Precision@5` alongside high `Hit Rate@5` and `Recall@5` therefore does not automatically indicate poor retrieval. That said, irrelevant candidates in the remaining Top-5 slots still matter—they add noise to the coding agent's context window and are tracked through `MRR`, `nDCG@5`, and failure analysis.

---

## Current Limitations

- **Manual memory ingestion:** Memories must currently be created, updated, and transitioned explicitly through the REST API.
- **No automated extraction yet:** Automated candidate extraction from pull requests, issues, code reviews, or incident reports is not implemented.
- **Dependence on memory quality and coverage:** Retrieval quality is limited by the accuracy, completeness, metadata hygiene, and lifecycle maintenance of the memories stored for a repository.
- **No multi-developer auth/RBAC:** User authentication, authorization, and audit logging are not implemented; repository isolation is currently enforced via `repository_id` scoping.
- **No task-level agent benchmarks yet:** While retrieval quality is benchmarked on `rq_golden_v2`, end-to-end improvements in coding-agent task outcomes (with vs. without RepoMind) have not yet been benchmarked.

---

## Configuration

Settings are loaded from environment variables or `.env` with the `REPOMIND_` prefix.

### Core, Database, Embeddings & MCP

| Variable | Default | Description |
| --- | --- | --- |
| `REPOMIND_ENV` | `development` | `development`, `test`, or `production` |
| `REPOMIND_DEBUG` | `false` | Enables FastAPI debug mode |
| `REPOMIND_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `REPOMIND_LOG_FORMAT` | `json` | `json` or `console` |
| `REPOMIND_HOST` | `0.0.0.0` | Server bind host |
| `REPOMIND_PORT` | `8000` | Server bind port |
| `REPOMIND_DATABASE_URL` | `None` | Async PostgreSQL URL (`postgresql+asyncpg://...`) |
| `REPOMIND_AUTO_MIGRATE` | `true` | Auto-create DB and run `alembic upgrade head` on startup |
| `REPOMIND_DB_POOL_SIZE` | `5` | SQLAlchemy connection pool size |
| `REPOMIND_DB_MAX_OVERFLOW` | `10` | SQLAlchemy max overflow connections |
| `REPOMIND_DB_POOL_TIMEOUT` | `30` | Pool timeout in seconds |
| `REPOMIND_DB_ECHO` | `false` | Enable SQLAlchemy SQL logging |
| `REPOMIND_EMBEDDING_PROVIDER` | `google` | Embedding provider (`google`) |
| `REPOMIND_EMBEDDING_MODEL` | `gemini-embedding-001` | Embedding model name |
| `REPOMIND_EMBEDDING_DIMENSIONS` | `1536` | Vector dimensions |
| `REPOMIND_GOOGLE_API_KEY` | `None` | Google GenAI API key (falls back to `GOOGLE_API_KEY` / `GEMINI_API_KEY`) |
| `REPOMIND_EMBEDDING_TIMEOUT_SECONDS` | `15.0` | Per-request embedding timeout (seconds) |
| `REPOMIND_EMBEDDING_MAX_RETRIES` | `3` | Retry count for transient errors/timeouts |
| `REPOMIND_EMBEDDING_RETRY_BACKOFF_SECONDS` | `0.5` | Base exponential backoff delay (seconds) |
| `REPOMIND_MCP_REPOSITORY_ID` | `None` | Optional repository ID to pin the MCP server to one workspace |

### Retrieval, Reranking & Diversity

| Variable | Default | Description |
| --- | --- | --- |
| `REPOMIND_RETRIEVAL_STRATEGY` | `hybrid_rrf` | `hybrid_rrf` or `hybrid_weighted` |
| `REPOMIND_RETRIEVAL_RRF_K` | `60` | RRF smoothing constant `k` |
| `REPOMIND_RETRIEVAL_VECTOR_WEIGHT` | `1.0` | Vector channel weight in RRF |
| `REPOMIND_RETRIEVAL_FTS_WEIGHT` | `0.7` | English FTS channel weight in RRF |
| `REPOMIND_RETRIEVAL_SIMPLE_FTS_WEIGHT` | `0.8` | Unstemmed `simple` FTS channel weight in RRF |
| `REPOMIND_RETRIEVAL_EXACT_IDENT_WEIGHT` | `1.2` | Exact technical identifier channel weight in RRF |
| `REPOMIND_RETRIEVAL_HUBNESS_PENALTY` | `0.0` | Optional dampening for long/generic hub memories |
| `REPOMIND_RERANK_ENABLED` | `false` | Enable Top-N → Top-K second-stage reranking |
| `REPOMIND_RERANK_BACKEND` | `none` | `none`, `lexical`, or `cross_encoder` |
| `REPOMIND_RERANK_CANDIDATE_K` | `10` | Candidate pool size fed into reranker |
| `REPOMIND_RERANK_MODEL` | `cross-encoder/ms-marco-MiniLM-L-6-v2` | Cross-encoder model name |
| `REPOMIND_MMR_ENABLED` | `false` | Enable MMR diversity selection |
| `REPOMIND_MMR_LAMBDA` | `0.75` | Relevance vs. diversity balance (`1.0` = pure relevance) |
| `REPOMIND_MMR_CANDIDATE_K` | `15` | Candidate pool size fed into MMR |

---

## Roadmap

### Implemented

- Core memory engine: FastAPI REST API, PostgreSQL + `pgvector` schema (`memories`, `memory_source_refs`, `memory_embeddings`, `memory_feedback`), async Alembic migrations, auto-migration on startup
- Lifecycle state machine, required provenance for `active` memories, soft-archiving, and atomic supersession
- Content-hash-aware Google GenAI (`gemini-embedding-001`) embedding pipeline with failure resilience
- Hybrid RRF retrieval (`vector`, `english` FTS, unstemmed `simple` FTS, exact technical identifiers, provenance `external_id`) plus optional `lexical` / `cross_encoder` reranking, MMR diversity selection, and related-memory discovery
- MCP server (`repomind-mcp`) with `search_memories`, `get_memory`, `get_related_memories`, and `report_memory_feedback`
- Reproducible retrieval evaluation framework (`evaluation/`) with `rq_golden_v2` dataset and embedding cache

### Planned

- **Automated ingestion & extraction pipeline:** LLM-based candidate extraction from PRs, code reviews, issues, incident reports, and design docs, plus the `submit_memory_candidate` MCP tool
- **Multi-developer auth & access control:** Authentication, organization/repository RBAC, and audit logging for centrally deployed shared instances
- **Scaled FTS indexing:** Stored generated `tsvector` columns with GIN indexes to avoid dynamic `to_tsvector()` evaluation on large repositories
- **Deduplication & conflict review workflows:** Guided review queues for near-duplicate and conflicting candidate memories
- **Task-level agent benchmarks:** Controlled evaluations comparing coding assistant outcomes with and without RepoMind retrieval

---

## Documentation

- [MCP Server Integration Guide](docs/mcp.md) — Tool reference, environment variables, Copilot & Claude Code setup
- [RAG & Retrieval Architecture](docs/RAG.md) — Indexing pipeline, query analysis, hybrid RRF fusion, reranking, MMR, and known trade-offs
- [Database & Schema Guide](docs/database.md) — PostgreSQL + `pgvector` setup, Alembic commands, and schema overview
- [High-Level Design (HLD)](docs/repomind-hld.md) — Problem framing, design principles, security model, and full phased roadmap
- [Phase 1 Architecture Design](docs/P1-architecture-design.md) — Initial modular monolith design and implementation plan
- [Evaluation Framework](evaluation/README.md) — Dataset schema, metric definitions, and CLI usage
- [RQ v2 Evaluation Report](evaluation/results/rq_v2_evaluation_report.md) — Detailed failure analysis and retrieval findings
