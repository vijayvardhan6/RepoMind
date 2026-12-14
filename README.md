# RepoMind

Repository-aware engineering memory system for AI coding assistants.

## Prerequisites

- **Python 3.12+**
- **PostgreSQL 16+ with `pgvector`** (either your **local PostgreSQL** installation with `pgvector`, or Docker Compose)
- **Google Gemini API Key** (for `gemini-embedding-001` embeddings; optional if you only run unit tests or health checks)

## Quickstart: Installation & Setup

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

Using `pip` with the requirements files:
```bash
pip install -r requirements-dev.txt
pip install -e .
```

Or using `uv` with `pyproject.toml`:
```bash
uv pip install -e ".[dev]"
```

For production/runtime-only installs:
```bash
pip install -r requirements.txt
pip install .
```

### 3. Configure Environment Variables

Copy `.env.example` to `.env` and fill in your Google API key:

**Windows (PowerShell):**
```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**
```bash
cp .env.example .env
```

Edit `.env`:
```dotenv
REPOMIND_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/repomind
REPOMIND_GOOGLE_API_KEY=your-google-genai-api-key
```

### 4. Start the API Server (Auto-Initializes Database & Migrations)

Make sure your local PostgreSQL is running (or optionally start Docker Postgres with `docker compose up -d postgres`), then run:

```bash
uvicorn repomind.main:app --reload
```

When `REPOMIND_DATABASE_URL` is set and `REPOMIND_AUTO_MIGRATE=true` (the default), starting the API server automatically:
1. Creates the target database (e.g. `repomind`) if it does not exist yet.
2. Runs `alembic upgrade head` to enable `pgvector` and create/update all tables and indexes.

Verify the server is running:
- Liveness: `http://localhost:8000/health`
- Readiness (checks Postgres + `pgvector`): `http://localhost:8000/ready`
- Swagger UI: `http://localhost:8000/docs`
- OpenAPI JSON: `http://localhost:8000/openapi.json`

## How to Test

### Run Unit & API Integration Tests (No Database Required)
```bash
pytest
```
> When PostgreSQL is not reachable, database integration tests in `tests/integration/test_database.py` skip automatically while all unit and FastAPI contract tests run.

### Run Full Integration Tests (With Live PostgreSQL + `pgvector`)
1. Start Postgres and run migrations:
   ```bash
   docker compose up -d postgres
   alembic upgrade head
   ```
2. Point `REPOMIND_TEST_DATABASE_URL` (or `REPOMIND_DATABASE_URL`) at your test database and run:
   ```bash
   pytest -v
   ```

### Run Linter
```bash
ruff check src tests
```

## How the Basic Flow Works

RepoMind stores canonical engineering memories in PostgreSQL, enforces lifecycle & provenance rules, indexes them with 1536-dimensional `gemini-embedding-001` vectors in `pgvector`, and retrieves them by cosine similarity.

### 1. Create a Memory (`POST /api/v1/repositories/{repository_id}/memories`)
Memories can be created as `pending` (drafts awaiting review, provenance optional) or `active` (trusted for retrieval, requires at least one entry in `source_references`).

On creation, RepoMind:
- Validates repository ID, scope, confidence, and provenance.
- Builds canonical embedding text from `title`, `memory_type`, and `content`.
- Calls Google GenAI (`RETRIEVAL_DOCUMENT`) and stores the vector in `memory_embeddings` with `status: "ready"` (or `status: "failed"` if the embedding API is unavailable, without losing the canonical memory).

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

### 2. Semantic Search (`POST /api/v1/memories/search`)
When an AI coding assistant or developer queries RepoMind:
- RepoMind embeds the natural-language `query` using `RETRIEVAL_QUERY`.
- Executes a `pgvector` cosine similarity query (`1 - cosine_distance`) using the HNSW index.
- Enforces `repository_id` isolation and SQL-level metadata filters (`service_name`, `module_name`, `memory_type`, `scope`, `status`, `tags`).
- Excludes `rejected`, `deprecated`, and `superseded` memories by default and only returns memories with `ready` embeddings.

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

### 3. Update, Transition, Supersede & Archive
- **Update (`PATCH .../memories/{memory_id}`)**: Partially updates mutable (`pending`/`active`) memories. Existing `source_references` are preserved if omitted. Embeddings are regenerated **only** when `title`, `memory_type`, or `content` changes.
- **Transition (`POST .../memories/{memory_id}/transition`)**: Moves memories through `pending -> active | rejected`, `active -> deprecated`, or `deprecated -> active`.
- **Supersede (`POST .../memories/{memory_id}/supersede`)**: Atomically marks an `active` memory as `superseded` and creates a new `active` replacement linked via `supersedes_memory_id`.
- **Archive (`DELETE .../memories/{memory_id}`)**: Soft-archives via lifecycle rules (`active -> deprecated`, `pending -> rejected`) rather than deleting historical evidence.

## Project Structure

```text
RepoMind/
├── alembic/
│   ├── env.py                          # Async Alembic migration runner
│   └── versions/                       # Database schema migrations
├── docs/
│   ├── architecture-design.md          # Phase 1 architecture & implementation plan
│   ├── database.md                     # PostgreSQL + pgvector setup & schema guide
│   └── repomind-hld.md                 # High-Level Design document
├── pyproject.toml                      # Package metadata, dependencies, pytest & ruff config
├── requirements.txt                    # Runtime dependencies
├── requirements-dev.txt                # Development & testing dependencies
├── docker-compose.yml                  # Local PostgreSQL + pgvector container
├── .env.example                        # Environment variable template
├── src/repomind/
│   ├── main.py                         # FastAPI app factory, lifespan, request-ID middleware
│   ├── core/
│   │   ├── config.py                   # Environment-backed Settings (REPOMIND_*)
│   │   ├── logging.py                  # Structured JSON/console logging + request_id context
│   │   └── exceptions.py               # Domain exception hierarchy
│   ├── db/
│   │   ├── base.py                     # SQLAlchemy DeclarativeBase & TimestampMixin
│   │   └── session.py                  # AsyncEngine, session factory, DB health probe
│   ├── models/
│   │   └── memory.py                   # Memory, MemorySourceReference, MemoryEmbedding ORM models
│   ├── schemas/
│   │   ├── common.py                   # BaseSchema, ErrorResponse, Health/Readiness, PaginatedResponse
│   │   ├── enums.py                    # MemoryType, MemoryStatus, MemoryScope, SourceRefType, Embedding*
│   │   ├── memory.py                   # Memory CRUD, lifecycle transition, supersession & filter DTOs
│   │   └── search.py                   # SemanticSearchRequest, SemanticSearchResponse DTOs
│   ├── embeddings/
│   │   ├── base.py                     # Provider-independent EmbeddingProvider protocol
│   │   ├── factory.py                  # Provider selection from Settings
│   │   └── google_genai.py             # Google GenAI (gemini-embedding-001) provider
│   ├── repositories/
│   │   └── memory_repo.py              # SQLAlchemy persistence, filtering & pgvector cosine search
│   ├── services/
│   │   ├── health_service.py           # Liveness & readiness evaluation logic
│   │   ├── lifecycle.py                # Memory lifecycle state machine & provenance rules
│   │   ├── embedding_service.py        # Document/query embedding orchestration & content hashing
│   │   ├── memory_service.py           # Memory CRUD, lifecycle, supersession & embedding updates
│   │   └── search_service.py           # Semantic search orchestration
│   ├── mcp/
│   │   ├── runtime.py                  # MCP lifespan, repo isolation & error translation
│   │   └── server.py                   # FastMCP server & tool adapters
│   └── api/
│       ├── deps.py                     # FastAPI dependency injection providers
│       ├── error_handlers.py           # Centralized exception-to-HTTP error mapping
│       └── v1/
│           ├── health.py               # GET /health and GET /ready endpoints
│           ├── memories.py             # Repository-scoped memory CRUD & lifecycle endpoints
│           ├── search.py               # POST /api/v1/memories/search endpoint
│           └── router.py               # API v1 router aggregation
└── tests/
    ├── conftest.py
    ├── unit/                           # Config, logging, schema, model, lifecycle & service tests
    └── integration/                    # Lifespan, DB/pgvector, and memory API tests
```

## Configuration

Settings are loaded from environment variables (or `.env`) with the `REPOMIND_` prefix:

| Variable | Default | Description |
| --- | --- | --- |
| `REPOMIND_ENV` | `development` | `development`, `test`, or `production` |
| `REPOMIND_DEBUG` | `false` | Enables FastAPI debug mode |
| `REPOMIND_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `REPOMIND_LOG_FORMAT` | `json` | `json` or `console` |
| `REPOMIND_HOST` | `0.0.0.0` | Server bind host |
| `REPOMIND_PORT` | `8000` | Server bind port |
| `REPOMIND_DATABASE_URL` | `None` | Async PostgreSQL connection string (`postgresql+asyncpg://...`) |
| `REPOMIND_AUTO_MIGRATE` | `true` | Auto-create database and run `alembic upgrade head` on startup |
| `REPOMIND_DB_POOL_SIZE` | `5` | SQLAlchemy connection pool size |
| `REPOMIND_DB_MAX_OVERFLOW` | `10` | SQLAlchemy max overflow connections |
| `REPOMIND_DB_POOL_TIMEOUT` | `30` | Connection pool timeout (seconds) |
| `REPOMIND_DB_ECHO` | `false` | Enable SQLAlchemy SQL logging |
| `REPOMIND_EMBEDDING_PROVIDER` | `google` | Embedding provider (`google`) |
| `REPOMIND_EMBEDDING_MODEL` | `gemini-embedding-001` | Embedding model name |
| `REPOMIND_EMBEDDING_DIMENSIONS` | `1536` | Embedding vector dimensions |
| `REPOMIND_GOOGLE_API_KEY` | `None` | Google GenAI API key (falls back to `GOOGLE_API_KEY` / `GEMINI_API_KEY`) |
| `REPOMIND_EMBEDDING_TIMEOUT_SECONDS` | `15.0` | Per-request embedding API timeout (seconds) |
| `REPOMIND_EMBEDDING_MAX_RETRIES` | `3` | Retry count for transient embedding errors/timeouts |
| `REPOMIND_EMBEDDING_RETRY_BACKOFF_SECONDS` | `0.5` | Base exponential backoff delay (seconds) |
| `REPOMIND_MCP_REPOSITORY_ID` | `None` | Optional repository ID to pin the MCP server to a single workspace |

## MCP Server (Copilot / Claude Code Integration)

RepoMind provides an MCP server (`python -m repomind.mcp` or `repomind-mcp`) exposing `search_memories`, `get_memory`, `get_related_memories`, and `report_memory_feedback` over `stdio`.

See [docs/mcp.md](docs/mcp.md) for installation, environment variables, Copilot (`.vscode/mcp.json`) and Claude Code configuration, tool verification, and example queries.

## API Endpoints

Interactive OpenAPI documentation is available at `/docs` (Swagger UI) and `/openapi.json`.

- `GET /health` & `GET /ready` — Liveness and readiness probes
- `POST /api/v1/repositories/{repository_id}/memories` — Create memory
- `GET /api/v1/repositories/{repository_id}/memories` — List memories with pagination & metadata filters
- `GET /api/v1/repositories/{repository_id}/memories/{memory_id}` — Retrieve memory by ID
- `PATCH /api/v1/repositories/{repository_id}/memories/{memory_id}` — Partial update
- `DELETE /api/v1/repositories/{repository_id}/memories/{memory_id}` — Archive memory
- `POST /api/v1/repositories/{repository_id}/memories/{memory_id}/transition` — Change lifecycle status
- `POST /api/v1/repositories/{repository_id}/memories/{memory_id}/supersede` — Supersede an active memory
- `POST /api/v1/memories/search` — Semantic similarity search

## Database & Migrations

See [docs/database.md](docs/database.md) for PostgreSQL + `pgvector` setup, Alembic migration commands, schema overview, and database integration test instructions.
