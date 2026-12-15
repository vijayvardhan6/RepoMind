# RepoMind — Phase 1: Core Memory Engine Architecture Design

## Repository Inspection & Existing Components

- **Current repository contents:** Only `docs/repomind-hld` exists. There is no `.git` directory, `pyproject.toml`, application code, Dockerfile, or database configuration.
- **Existing reusable components:** None; Phase 1 starts from a clean slate.

---

## 1. Proposed Architecture

Phase 1 will be built as a **modular layered monolith** in FastAPI backed by PostgreSQL + `pgvector`. Keeping everything in one deployable process with strict internal module boundaries satisfies all Phase 1 requirements without introducing premature infrastructure (Redis, Kafka, microservices) and gives Phase 2 (Ingestion & MCP) and Phase 3 (Auth, Hybrid Retrieval, Evaluation) a stable internal service boundary to call.

```text
HTTP Client (curl / Swagger / Phase 2 Ingestion or MCP adapter)
   │
   ▼
[ API Layer ]           FastAPI routers, Pydantic request/response schemas, DI wiring
   │
   ▼
[ Service Layer ]       MemoryService (CRUD, lifecycle transitions, supersession),
   │                    SearchService (query embedding, filtering, cosine ranking)
   ├───────────────────────────┐
   ▼                           ▼
[ Repository Layer ]    [ Embedding Abstraction ]
SQLAlchemy ORM/queries  EmbeddingProvider (Protocol)
PostgreSQL + pgvector   └─ Concrete provider (e.g., OpenAI / local / fake for tests)
```

### Key Design Decisions & Explicit Assumptions

1. **Async stack (`asyncpg` + SQLAlchemy 2.0 `AsyncSession`):**
   - *Choice:* Use async SQLAlchemy + `asyncpg` (and `pgvector.sqlalchemy.Vector`) with FastAPI `async def` endpoints.
   - *Tradeoff:* Slightly steeper setup than sync `psycopg`, especially with Alembic (configured with `async_engine_from_config`), but matches FastAPI's async I/O model when calling external embedding APIs and avoids blocking the event loop.
2. **Synchronous embedding generation on write (no background queue):**
   - *Assumption:* Without Redis/Kafka in Phase 1, `MemoryService` calls `EmbeddingProvider.embed()` before committing—or writes the canonical record and embedding in a single DB transaction after obtaining the vector.
   - *Tradeoff:* Write latency depends on the embedding provider, and an embedding outage fails writes (or leaves a record unindexed if split). To avoid holding DB locks during network calls, compute the embedding *before* opening/committing the DB write transaction, or store `embedding_status` (`ready` / `failed`) if eventual re-indexing is desired. (See Open Question #4.)
3. **Separate `memory_embeddings` table vs. column on `memories`:**
   - *Choice:* Store embeddings in a dedicated `memory_embeddings` table (`memory_id`, `model_name`, `dimensions`, `embedding`) rather than a single column on `memories`.
   - *Tradeoff:* Adds one join on vector search, but directly honors the HLD ("Embeddings are an index for retrieval, not the source of truth" and "Allows model changes without redesigning storage"). Because `pgvector` indexes require a fixed vector dimension, a separate table also allows dual-writing or re-indexing when switching models later.
4. **Strict `repository_id` isolation without full AuthN/AuthZ yet:**
   - *Assumption:* Per HLD Phase 3 Part A, user authentication and RBAC belong to Phase 3. In Phase 1, every read/search/mutation endpoint requires `repository_id` (enforced in all SQL `WHERE` clauses) and records `created_by` / `updated_by` as caller-supplied metadata strings.
5. **Default search excludes non-active memories:**
   - *Assumption:* Semantic search defaults to `status = 'active'` so `pending`, `rejected`, `superseded`, and `deprecated` memories never silently pollute results, while allowing explicit `statuses` filters when callers want historical (`superseded`/`deprecated`) or review (`pending`) views.
6. **Memory types include `operational_knowledge`:**
   - *Assumption:* The HLD Section 6.2 defines 7 memory types (`decision`, `constraint`, `incident`, `pattern`, `pitfall`, `dependency`, `operational_knowledge`). Phase 1 includes all 7 from the HLD.

---

## 2. Project Directory Structure

```text
RepoMind/
├── docs/
│   └── repomind-hld
├── alembic/
│   ├── env.py
│   ├── script.py.mako
│   └── versions/
├── src/
│   └── repomind/
│       ├── __init__.py
│       ├── main.py                  # FastAPI app factory, lifespan, exception handlers
│       ├── core/
│       │   ├── config.py            # Pydantic BaseSettings (DB URL, embedding config, log level)
│       │   ├── logging.py           # Structured JSON/key-value logging setup
│       │   └── exceptions.py        # Domain exceptions (NotFound, InvalidTransition, Conflict, EmbeddingError)
│       ├── db/
│       │   ├── base.py              # SQLAlchemy DeclarativeBase + common mixins
│       │   └── session.py           # AsyncEngine, async_sessionmaker, get_db dependency
│       ├── models/
│       │   └── memory.py            # ORM models: Memory, MemorySourceRef, MemoryEmbedding
│       ├── schemas/
│       │   ├── common.py            # Enums (MemoryType, MemoryStatus, SourceRefType, VisibilityScope)
│       │   ├── memory.py            # Create/Update/Transition/Supersede/Read DTOs
│       │   └── search.py            # SearchRequest, SearchFilters, SearchResultItem, SearchResponse
│       ├── embeddings/
│       │   ├── base.py              # EmbeddingProvider Protocol + EmbeddingResult dataclass
│       │   ├── factory.py           # Provider selection from Settings
│       │   └── openai_compat.py     # Concrete HTTP provider (OpenAI / compatible local servers like Ollama/vLLM)
│       ├── repositories/
│       │   └── memory_repo.py       # All SQLAlchemy queries, metadata filtering, pgvector similarity query
│       ├── services/
│       │   ├── lifecycle.py         # Pure state-machine validation & supersession rules
│       │   ├── memory_service.py    # Orchestrates CRUD, provenance validation, lifecycle, embedding updates
│       │   └── search_service.py    # Query embedding, filter normalization, search orchestration
│       └── api/
│           ├── deps.py              # FastAPI Depends factories (session, embedding provider, services)
│           ├── error_handlers.py    # Maps domain exceptions -> HTTP status codes (404, 409, 422, 502)
│           └── v1/
│               ├── router.py        # Aggregates v1 routers
│               ├── health.py        # GET /health (liveness + DB/pgvector readiness)
│               └── memories.py      # CRUD, lifecycle transitions, supersession, semantic search endpoints
├── tests/
│   ├── conftest.py                  # Test DB fixtures, rollback/truncate isolation, FakeEmbeddingProvider
│   ├── unit/
│   │   ├── test_lifecycle.py
│   │   ├── test_schemas.py
│   │   └── test_memory_service.py
│   └── integration/
│       ├── test_migrations.py
│       ├── test_memory_repo.py
│       └── test_memories_api.py
├── alembic.ini
├── pyproject.toml
├── Dockerfile
├── docker-compose.yml               # Local PostgreSQL (pgvector/pgvector:pg16) + app service
└── .env.example
```

---

## 3. Database Design

PostgreSQL 16+ with `CREATE EXTENSION IF NOT EXISTS vector;` (managed in the initial Alembic migration).

### Entity Relationship Overview

```text
memories (1) ────────< (N) memory_source_refs
   │
   ├──────── (0..1) memory_embeddings
   │
   └──────── (0..1) memories (self-FK: supersedes_id -> memories.id)
```

### Tables & Columns

#### 1. `memories` (Canonical Source of Truth)
| Column | Type | Constraints / Notes |
| --- | --- | --- |
| `id` | `UUID` | PK (`uuid4` or application-generated UUIDv7) |
| `repository_id` | `VARCHAR(255)` | `NOT NULL`, indexed; enforces repo isolation |
| `organization_id` | `VARCHAR(255)` | `NULL` in Phase 1 (future-proofs Phase 3 org scoping) |
| `visibility_scope` | `VARCHAR(32)` | `NOT NULL DEFAULT 'repository'` (`personal`, `repository`, `organization`) |
| `title` | `VARCHAR(300)` | `NOT NULL` |
| `content` | `TEXT` | `NOT NULL` |
| `memory_type` | `VARCHAR(32)` | `NOT NULL`, CHECK in `('decision','constraint','incident','pattern','pitfall','dependency','operational_knowledge')` |
| `status` | `VARCHAR(24)` | `NOT NULL DEFAULT 'pending'`, CHECK in `('pending','active','superseded','deprecated','rejected')` |
| `service` | `VARCHAR(128)` | `NULL` (from `scope.service`) |
| `module` | `VARCHAR(128)` | `NULL` (from `scope.module`) |
| `paths` | `TEXT[]` | `NOT NULL DEFAULT '{}'` (from `scope.paths`, e.g. `["src/payments/retry/**"]`) |
| `tags` | `TEXT[]` | `NOT NULL DEFAULT '{}'` |
| `confidence` | `DOUBLE PRECISION` | `NOT NULL DEFAULT 1.0`, CHECK `confidence >= 0.0 AND confidence <= 1.0` |
| `supersedes_id` | `UUID` | `NULL`, FK -> `memories(id) ON DELETE RESTRICT`, `UNIQUE` |
| `created_by` | `VARCHAR(255)` | `NOT NULL` |
| `updated_by` | `VARCHAR(255)` | `NULL` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` |

**Indexes on `memories`:**
- `ix_memories_repo_status_type`: B-tree `(repository_id, status, memory_type)` — primary filter path.
- `ix_memories_repo_scope`: B-tree `(repository_id, service, module)` — service/module narrowing.
- `ix_memories_paths_gin`: GIN `(paths)` — array overlap/containment queries.
- `ix_memories_tags_gin`: GIN `(tags)` — tag filtering.
- `ix_memories_supersedes_id`: B-tree `(supersedes_id)` — reverse/chain lookup.

#### 2. `memory_source_refs` (Provenance)
| Column | Type | Constraints / Notes |
| --- | --- | --- |
| `id` | `UUID` | PK |
| `memory_id` | `UUID` | `NOT NULL`, FK -> `memories(id) ON DELETE CASCADE` |
| `ref_type` | `VARCHAR(32)` | `NOT NULL` (e.g., `pull_request`, `incident`, `commit`, `issue`, `document`, `manual_note`) |
| `url` | `TEXT` | `NULL` |
| `commit_sha` | `VARCHAR(64)` | `NULL` |
| `external_id` | `VARCHAR(255)` | `NULL` (e.g., PR/incident number or ticket key) |
| `description` | `TEXT` | `NULL` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` |

- **Constraint:** At least one of `url`, `commit_sha`, `external_id`, or `description` must be non-null (`CHECK` constraint) so provenance records are never empty shells.
- **Index:** B-tree `(memory_id)`.

#### 3. `memory_embeddings` (Vector Retrieval Index)
| Column | Type | Constraints / Notes |
| --- | --- | --- |
| `memory_id` | `UUID` | PK & FK -> `memories(id) ON DELETE CASCADE` |
| `model_name` | `VARCHAR(128)` | `NOT NULL` |
| `dimensions` | `INTEGER` | `NOT NULL` |
| `content_hash` | `VARCHAR(64)` | `NOT NULL` (SHA-256 of embedded text `{title}\n{content}\n{tags}`, prevents redundant re-embedding on metadata-only edits) |
| `embedding` | `VECTOR(1536)` | `NOT NULL` (dimension configured via initial migration / settings; see Open Question #3) |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` |

- **Index:** `ix_memory_embeddings_hnsw` using `hnsw (embedding vector_cosine_ops)` for fast cosine similarity search (`<=>` operator). Note: filter selectivity with `pgvector` HNSW works best with `pgvector >= 0.8` iterative index scans when combining strict `WHERE repository_id = ...` filters with top-K vector search.

---

## 4. Module Responsibilities & Interfaces

Dependency rule: **strictly acyclic downward flow** (`api` -> `services` -> `repositories` / `embeddings` -> `db` / `models`). `schemas` and `core` are shared across layers without importing ORM models or FastAPI.

### `core/`
- `config.py`: `Settings(BaseSettings)` holding `database_url`, `embedding_provider`, `embedding_model`, `embedding_dimensions`, `embedding_api_key`, `embedding_base_url`, `log_level`.
- `exceptions.py`: Domain error hierarchy (`RepoMindError`, `MemoryNotFoundError`, `InvalidLifecycleTransitionError`, `CrossRepositoryReferenceError`, `ProvenanceRequiredError`, `EmbeddingProviderError`).

### `embeddings/`
- `base.py`:
  ```python
  class EmbeddingProvider(Protocol):
      @property
      def model_name(self) -> str: ...
      @property
      def dimensions(self) -> int: ...
      async def embed(self, text: str) -> list[float]: ...
      async def embed_batch(self, texts: list[str]) -> list[list[float]]: ...
  ```
- `openai_compat.py`: Minimal `httpx.AsyncClient` implementation supporting OpenAI `/v1/embeddings` and compatible self-hosted endpoints (Ollama/vLLM/LiteLLM). Validates returned vector length against `self.dimensions`.
- `factory.py`: Instantiates the configured provider once during FastAPI lifespan so HTTP connection pools are reused.

### `repositories/memory_repo.py`
- Pure data-access methods accepting `AsyncSession` and domain inputs/filters; **no business rules or HTTP concepts**.
- Key methods:
  - `create(memory: Memory, source_refs: list[MemorySourceRef], embedding: MemoryEmbedding | None) -> Memory`
  - `get_by_id(repository_id: str, memory_id: UUID) -> Memory | None` (eager-loads `source_refs`)
  - `list_memories(repository_id: str, filters: MemoryListFilters, limit: int, offset: int) -> tuple[list[Memory], int]`
  - `update(memory: Memory, new_source_refs: list[MemorySourceRef] | None, new_embedding: MemoryEmbedding | None) -> Memory`
  - `upsert_embedding(embedding: MemoryEmbedding) -> None`
  - `search_semantic(repository_id: str, query_vector: list[float], model_name: str, filters: SearchFilters, limit: int) -> list[tuple[Memory, float]]` (joins `memories` and `memory_embeddings`, filters by `repository_id`, `status`, `memory_type`, `service`, `module`, `tags`, `paths`, `min_confidence`, orders by cosine distance `embedding <=> query_vector`).

### `services/`
- `lifecycle.py`: Pure functions defining allowed transitions and invariants:
  - `pending -> active | rejected`
  - `active -> superseded | deprecated`
  - `deprecated -> active` (optional restore; otherwise terminal)
  - `superseded`, `rejected` -> terminal
  - Validates that `active` memories satisfy provenance rules (e.g., `>= 1` source reference).
- `memory_service.py`:
  - Coordinates `MemoryRepository` and `EmbeddingProvider`.
  - **Create:** validates schema/provenance, computes canonical text hash, generates embedding, persists in one transaction.
  - **Update:** if `title`, `content`, or `tags` changed (hash mismatch), regenerates embedding and updates `memory_embeddings`; metadata-only updates skip embedding calls.
  - **Transition / Supersede:** executes within a single transaction; when creating or activating memory `B` that supersedes `A`, verifies `A` belongs to the same `repository_id` and is `active`, sets `A.status = 'superseded'`, and links `B.supersedes_id = A.id`.
- `search_service.py`:
  - Embeds the natural-language query via `EmbeddingProvider`, delegates filtered cosine search to `MemoryRepository`, converts cosine distance to similarity score (`1 - distance`), and returns memories with provenance and lifecycle metadata.

### `api/v1/memories.py`
Thin HTTP adapters mapping REST payloads to service calls. Suggested Phase 1 endpoints (scoped under `/api/v1/repositories/{repository_id}/memories` so repository isolation is explicit in the URL contract):
- `POST /api/v1/repositories/{repository_id}/memories` — Create memory (`pending` or `active`)
- `GET /api/v1/repositories/{repository_id}/memories` — List/filter memories (`status`, `memory_type`, `service`, `module`, `tags`, pagination)
- `GET /api/v1/repositories/{repository_id}/memories/{memory_id}` — Get memory with `source_refs` & `supersedes_id`
- `PATCH /api/v1/repositories/{repository_id}/memories/{memory_id}` — Update content/scope/tags/source_refs (re-embeds on content change)
- `POST /api/v1/repositories/{repository_id}/memories/{memory_id}/transition` — Change lifecycle status (`activate`, `deprecate`, `reject`)
- `POST /api/v1/repositories/{repository_id}/memories/{memory_id}/supersede` — Atomically create replacement memory & mark target `superseded`
- `POST /api/v1/repositories/{repository_id}/memories:search` — Semantic search with metadata/path/lifecycle filters

---

## 5. Implementation Sequence

Each task is small, independently reviewable, and produces verifiable output:

1. **Task 1 — Project Scaffold & Local Postgres/pgvector Environment**
   - `pyproject.toml` (FastAPI, SQLAlchemy 2, `asyncpg`, `pgvector`, Pydantic v2, `alembic`, `httpx`, `pytest`, `ruff`), `core/config.py`, `core/logging.py`, `docker-compose.yml` (`pgvector/pgvector:pg16`), `/health` endpoint.
   - *Verify:* `docker compose up -d` starts DB; `uvicorn` starts and `/health` returns 200.
2. **Task 2 — Database Session, ORM Models & Initial Alembic Migration**
   - `db/base.py`, `db/session.py`, `models/memory.py`, `alembic/env.py` (async), initial migration enabling `vector` extension and creating `memories`, `memory_source_refs`, `memory_embeddings` + indexes.
   - *Verify:* `alembic upgrade head` and `alembic downgrade base` succeed cleanly on a fresh database.
3. **Task 3 — Pydantic Schemas & Domain Exceptions**
   - `schemas/common.py`, `schemas/memory.py`, `schemas/search.py`, `core/exceptions.py`.
   - *Verify:* Unit tests for validation edge cases (confidence bounds, empty source refs, valid types/statuses).
4. **Task 4 — Embedding Provider Abstraction**
   - `embeddings/base.py`, `embeddings/openai_compat.py`, `embeddings/factory.py`.
   - *Verify:* Unit tests with mocked HTTP responses (success, dimension mismatch, timeout/provider error).
5. **Task 5 — Memory Repository (CRUD & Provenance Persistence)**
   - `repositories/memory_repo.py` for create, get (repo-scoped), list with metadata filters, update, and source ref replacement.
   - *Verify:* Integration tests against real Postgres confirming cross-repository isolation and cascade behavior.
6. **Task 6 — Lifecycle State Machine & Memory Service**
   - `services/lifecycle.py`, `services/memory_service.py` covering creation, content-hash-aware re-embedding, transitions (`pending -> active/rejected`, `active -> deprecated`), and atomic supersession.
   - *Verify:* Unit tests for all valid/invalid state transitions + integration tests for atomic supersession rollback on failure.
7. **Task 7 — Semantic Search (Repository + Service)**
   - `search_semantic` query in `memory_repo.py` (pgvector cosine distance + `repository_id`, `status`, `memory_type`, `service`, `module`, `tags`, `paths` filtering) and `services/search_service.py`.
   - *Verify:* Integration tests with deterministic vectors verifying cosine ranking, default exclusion of `pending`/`superseded`/`rejected`, and scope/path filtering.
8. **Task 8 — FastAPI v1 Endpoints & Error Mapping**
   - `api/deps.py`, `api/error_handlers.py`, `api/v1/memories.py`, `api/v1/router.py`.
   - *Verify:* Full API integration tests covering status codes (201, 200, 404, 409 for invalid transition/supersession conflict, 422 validation), OpenAPI schema generation.
9. **Task 9 — End-to-End Smoke Verification & Developer Docs**
   - `README.md` / `.env.example` / curl or script walkthrough matching Phase 1 completion criteria in the HLD.

---

## 6. Testing Strategy

| Layer | Scope | Approach & Tooling |
| --- | --- | --- |
| **Unit Tests** (`tests/unit/`) | `lifecycle.py`, Pydantic schemas, `MemoryService` orchestration, `openai_compat.py` HTTP error handling | Fast, zero-DB tests using `FakeEmbeddingProvider` (deterministic unit vectors) and in-memory mocks/fakes where appropriate. Exhaustively test state transitions and provenance rules. |
| **Migration Tests** (`tests/integration/test_migrations.py`) | Alembic up/down scripts | Run `alembic upgrade head` -> `downgrade base` -> `upgrade head` against a clean Postgres+pgvector container. |
| **Repository & Search Integration** (`tests/integration/test_memory_repo.py`) | SQL queries, constraints, transactions, `pgvector` HNSW/cosine search | Run against real PostgreSQL + `pgvector` (Docker) with per-test transaction rollback or table truncation. Specifically test cross-repository isolation, `paths`/`tags` filtering, `content_hash` skipping, and atomic supersession. |
| **API Contract Tests** (`tests/integration/test_memories_api.py`) | FastAPI routers, DI, error handlers, serialization | `httpx.AsyncClient` with `ASGITransport` overriding only `EmbeddingProvider` with `FakeEmbeddingProvider` while hitting the real test PostgreSQL database. |

---

## 7. Architectural Gaps, Ambiguities & Open Questions

1. **Path Matching Semantics (`scope.paths`):**
   - HLD Section 6.1 stores globs like `"src/payments/retry/**"`, and retrieval filters by `scope.paths` (Section 10.2).
   - *Ambiguity:* When a search passes `paths: ["src/payments/retry/client.py"]`, does a memory scoped to `"src/payments/retry/**"` match via glob matching, prefix matching, or exact array overlap? SQL GIN array overlap only does exact string equality; glob matching requires either SQL `LIKE` prefix normalization or Python post-filtering on candidate rows.
2. **Provenance Enforcement on `active` vs `pending` Memories:**
   - HLD Section 14.3 targets `100%` source coverage for trusted memories.
   - *Question:* Should Phase 1 reject creating/activating an `active` memory without at least one `source_ref`, or allow `manual_note` as a valid `source_ref` type when a developer enters tribal knowledge directly?
3. **Embedding Dimension Pinning:**
   - `pgvector` indexes (`HNSW` / `IVFFlat`) require a fixed column dimension (e.g., `VECTOR(1536)` or `VECTOR(768)`).
   - *Question:* Which default embedding provider and vector dimension should Phase 1 target initially (e.g., OpenAI `text-embedding-3-small` at 1536, or a local model like `nomic-embed-text` at 768)? Changing dimensions later requires a dedicated migration or re-index table.
4. **Embedding Failure Handling on Write:**
   - Since there is no background worker queue in Phase 1, if the external embedding API is temporarily unreachable during `POST /memories`: should the API fail the request (`502`/`503`) so canonical storage and index stay consistent, or persist the `Memory` in Postgres with an `unindexed` flag and provide a re-index endpoint?
5. **Lexical Search in Phase 1 vs. Phase 3:**
   - Phase 1 specifies "semantic search", while Phase 3 Part B specifies "hybrid retrieval combining lexical and vector search".
   - *Question:* Should Phase 1 strictly implement pgvector semantic search + metadata filters, or also include a PostgreSQL `tsvector` generated column now so hybrid search can be added in Phase 3 without a schema migration?
6. **Repository Registry vs. Arbitrary `repository_id` Strings:**
   - HLD Section 6.1 uses string identifiers like `"payments-service"`.
   - *Question:* In Phase 1, is `repository_id` an unmanaged string identifier on `memories`, or should we introduce a `repositories` table now to prevent typo-fragmented namespaces (e.g., `"payments-service"` vs `"payments_service"`)?
7. **Supersession Topology:**
   - Can a single memory be superseded by only one replacement (`1 -> 1` chain), or can multiple new memories supersede one broad legacy decision (`N -> 1`, requiring a join table instead of a single `supersedes_id` FK)?
8. **Deleting Memories (`DELETE` vs. `rejected`/`deprecated`):**
   - HLD Section 12.2 states old decisions should not simply be deleted, while Section 13 requires supporting deletion policies. Should Phase 1 expose a hard `DELETE` endpoint (for removing accidentally committed secrets) in addition to `rejected`/`deprecated` lifecycle transitions?
