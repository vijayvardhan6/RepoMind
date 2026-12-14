"""Integration tests for PostgreSQL, pgvector, Alembic migrations, and memory ORM models.

These tests run against a real PostgreSQL + pgvector instance configured via
``REPOMIND_TEST_DATABASE_URL`` (or ``REPOMIND_DATABASE_URL``). If no PostgreSQL
server is reachable, the tests skip cleanly with an informative message.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from repomind.core.config import Settings
from repomind.db.session import check_database_health, create_db_engine, create_session_factory
from repomind.models.memory import Memory, MemoryEmbedding, MemorySourceReference
from repomind.schemas.enums import MemoryScope, MemoryStatus, MemoryType, SourceRefType


def _resolve_test_db_url() -> str:
    return (
        os.getenv("REPOMIND_TEST_DATABASE_URL")
        or os.getenv("REPOMIND_DATABASE_URL")
        or "postgresql+asyncpg://postgres:postgres@localhost:5432/repomind"
    )


def _unit_vector(dim: int = 1536, hot_index: int = 0) -> list[float]:
    vec = [0.0] * dim
    vec[hot_index] = 1.0
    return vec


@pytest.fixture
async def db_engine() -> AsyncIterator[AsyncEngine]:
    """Ensure a reachable PostgreSQL + pgvector database and run migrations."""
    db_url = _resolve_test_db_url()
    settings = Settings(_env_file=None, database_url=db_url, env="test")
    engine = create_db_engine(settings)

    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        await engine.dispose()
        pytest.skip(f"PostgreSQL+pgvector test database not reachable ({db_url}): {exc}")

    os.environ["REPOMIND_DATABASE_URL"] = db_url
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")

    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def db_session(db_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """Provide an isolated async session that rolls back after each test."""
    factory: async_sessionmaker[AsyncSession] = create_session_factory(db_engine)
    async with db_engine.connect() as conn:
        trans = await conn.begin()
        async with AsyncSession(bind=conn, expire_on_commit=False) as session:
            try:
                yield session
            finally:
                await session.close()
        await trans.rollback()
    # Keep factory referenced so linter knows it's exercised in integration flow.
    assert factory is not None


async def test_database_health_reports_pgvector_ready(db_engine: AsyncEngine) -> None:
    check = await check_database_health(db_engine)
    assert check.healthy is True
    assert check.name == "postgres"
    assert "pgvector" in (check.detail or "")


async def test_alembic_downgrade_and_upgrade_roundtrip(db_engine: AsyncEngine) -> None:
    cfg = Config("alembic.ini")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")

    async with db_engine.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' AND tablename IN "
                "('memories', 'memory_source_refs', 'memory_embeddings')"
            )
        )
        tables = {row[0] for row in result.fetchall()}
    assert tables == {"memories", "memory_source_refs", "memory_embeddings"}


async def test_create_memory_with_provenance_and_embeddings(db_session: AsyncSession) -> None:
    memory = Memory(
        repository_id="acme/payments",
        service_name="checkout",
        module_name="retry_policy",
        title="Exponential backoff capped at 30s",
        content="Payment gateway retries must cap exponential backoff at 30 seconds.",
        memory_type=MemoryType.CONSTRAINT.value,
        scope=MemoryScope.REPOSITORY.value,
        status=MemoryStatus.ACTIVE.value,
        confidence=0.95,
        tags=["payments", "resilience"],
        scope_paths=["src/checkout/retry/**"],
        extra_metadata={"jira_project": "PAY"},
        created_by="alice@acme.dev",
    )
    memory.source_references.append(
        MemorySourceReference(
            ref_type=SourceRefType.PULL_REQUEST.value,
            external_id="PR-412",
            url="https://github.com/acme/payments/pull/412",
        )
    )
    memory.embeddings.append(
        MemoryEmbedding(
            embedding_model="text-embedding-3-small",
            dimensions=1536,
            content_hash="abc123",
            embedding=_unit_vector(hot_index=0),
        )
    )

    db_session.add(memory)
    await db_session.flush()

    stmt = (
        select(Memory)
        .where(Memory.id == memory.id)
        .options(selectinload(Memory.source_references), selectinload(Memory.embeddings))
    )
    loaded = (await db_session.execute(stmt)).scalar_one()

    assert loaded.repository_id == "acme/payments"
    assert loaded.created_at is not None
    assert loaded.updated_at is not None
    assert len(loaded.source_references) == 1
    assert loaded.source_references[0].external_id == "PR-412"
    assert len(loaded.embeddings) == 1
    assert loaded.embeddings[0].embedding_model == "text-embedding-3-small"


async def test_embedding_model_migration_and_cosine_search(db_session: AsyncSession) -> None:
    m1 = Memory(
        repository_id="acme/payments",
        title="Idempotency key TTL is 24h",
        content="Idempotency records expire after 24 hours.",
        memory_type=MemoryType.DECISION.value,
        status=MemoryStatus.ACTIVE.value,
        created_by="bob@acme.dev",
    )
    m2 = Memory(
        repository_id="acme/payments",
        title="Deprecated retry note",
        content="Old retry note.",
        memory_type=MemoryType.PITFALL.value,
        status=MemoryStatus.DEPRECATED.value,
        created_by="bob@acme.dev",
    )
    db_session.add_all([m1, m2])
    await db_session.flush()

    # Store embeddings for two different models on the same memory (model migration).
    db_session.add_all(
        [
            MemoryEmbedding(
                memory_id=m1.id,
                embedding_model="model-v1",
                dimensions=1536,
                content_hash="hash-1",
                embedding=_unit_vector(hot_index=1),
            ),
            MemoryEmbedding(
                memory_id=m1.id,
                embedding_model="model-v2",
                dimensions=1536,
                content_hash="hash-1",
                embedding=_unit_vector(hot_index=2),
            ),
            MemoryEmbedding(
                memory_id=m2.id,
                embedding_model="model-v2",
                dimensions=1536,
                content_hash="hash-2",
                embedding=_unit_vector(hot_index=2),
            ),
        ]
    )
    await db_session.flush()

    query_vec = _unit_vector(hot_index=2)
    stmt = (
        select(Memory, MemoryEmbedding.embedding.cosine_distance(query_vec).label("distance"))
        .join(MemoryEmbedding, MemoryEmbedding.memory_id == Memory.id)
        .where(
            Memory.repository_id == "acme/payments",
            Memory.status == MemoryStatus.ACTIVE.value,
            MemoryEmbedding.embedding_model == "model-v2",
        )
        .order_by("distance")
        .limit(5)
    )
    rows = (await db_session.execute(stmt)).all()
    assert len(rows) == 1
    assert rows[0][0].id == m1.id
    assert rows[0][1] == pytest.approx(0.0, abs=1e-6)


async def test_constraints_and_supersession_integrity(db_session: AsyncSession) -> None:
    # Invalid confidence should violate CHECK constraint.
    bad_confidence = Memory(
        repository_id="acme/payments",
        title="Bad confidence",
        content="Confidence > 1.0 should fail.",
        memory_type=MemoryType.DECISION.value,
        confidence=1.5,
        created_by="alice@acme.dev",
    )
    db_session.add(bad_confidence)
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()

    # Self-supersession should violate CHECK constraint.
    self_id = uuid.uuid4()
    self_sup = Memory(
        id=self_id,
        repository_id="acme/payments",
        title="Self supersede",
        content="Cannot supersede self.",
        memory_type=MemoryType.DECISION.value,
        supersedes_memory_id=self_id,
        created_by="alice@acme.dev",
    )
    db_session.add(self_sup)
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()
