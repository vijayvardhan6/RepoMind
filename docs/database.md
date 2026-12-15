# Database Infrastructure & Canonical Memory Schema

RepoMind uses **PostgreSQL 16+** with the **`pgvector`** extension, accessed asynchronously via **SQLAlchemy 2.0 (`asyncpg`)** and managed with **Alembic** migrations.

## 1. Prerequisites & Local Startup

Start a local PostgreSQL + `pgvector` instance using Docker Compose:

```bash
docker compose up -d postgres
```

Wait until the container is healthy (`pg_isready`), then copy `.env.example` to `.env` and ensure `REPOMIND_DATABASE_URL` is set:

```bash
REPOMIND_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/repomind
```

## 2. Running Migrations

Apply all migrations (this automatically enables `CREATE EXTENSION IF NOT EXISTS vector`):

```bash
alembic upgrade head
```

Inspect generated SQL without a live database:

```bash
alembic upgrade head --sql
```

Revert the latest migration:

```bash
alembic downgrade -1
```

Create a new migration after editing ORM models in `src/repomind/models/`:

```bash
alembic revision --autogenerate -m "describe_change"
```

## 3. Canonical Memory Schema Overview

The schema separates canonical engineering knowledge from provenance and vector retrieval indexes:

1. **`memories`** (Canonical Source of Truth)
   - Identity & isolation: `id` (UUID PK), `repository_id` (required), `scope` (`personal`, `repository`, `organization`), `service_name`, `module_name`, `scope_paths` (`TEXT[]`).
   - Knowledge & classification: `title`, `content`, `memory_type` (`decision`, `constraint`, `incident`, `pattern`, `pitfall`, `dependency`, `operational_knowledge`), `tags` (`TEXT[]`), `extra_metadata` (`JSONB`).
   - Lifecycle & lineage: `status` (`pending`, `active`, `superseded`, `deprecated`, `rejected`), `confidence` (`0.0`–`1.0`), `supersedes_memory_id` (self-FK `ON DELETE RESTRICT`, `UNIQUE`, non-self `CHECK`).
   - Audit: `created_by`, `updated_by`, `created_at`, `updated_at`.
2. **`memory_source_refs`** (Normalized Provenance)
   - `id` (UUID PK), `memory_id` (FK -> `memories.id` `ON DELETE CASCADE`), `ref_type` (`pull_request`, `incident`, `commit`, `issue`, `document`, `manual_note`), `url`, `commit_sha`, `external_id`, `description`, timestamps.
   - `CHECK` constraint guarantees at least one locator (`url`, `commit_sha`, `external_id`, or `description`) is present.
3. **`memory_embeddings`** (Decoupled Vector Retrieval Index)
   - `id` (UUID PK), `memory_id` (FK -> `memories.id` `ON DELETE CASCADE`), `embedding_model`, `dimensions`, `content_hash` (SHA-256), `embedding` (`VECTOR(1536)`), timestamps.
   - `UNIQUE (memory_id, embedding_model)` allows zero-downtime re-indexing when the embedding model changes.
   - HNSW cosine index (`vector_cosine_ops`) for fast approximate nearest-neighbor search.

## 4. Running Database Integration Tests

Point `REPOMIND_TEST_DATABASE_URL` (or `REPOMIND_DATABASE_URL`) at a running PostgreSQL + `pgvector` database and run:

```bash
pytest tests/integration/test_database.py
```

If no PostgreSQL instance is reachable, database integration tests skip automatically while unit/schema tests continue to run.
