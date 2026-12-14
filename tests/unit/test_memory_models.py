"""Unit tests for database configuration, ORM metadata, and offline Alembic DDL."""

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

import repomind.models  # noqa: F401
from repomind.core.config import Settings
from repomind.db.base import Base
from repomind.db.session import create_db_engine
from repomind.models.memory import Memory, MemoryEmbedding, MemorySourceReference
from repomind.schemas.enums import MemoryScope, MemoryStatus, MemoryType, SourceRefType


def test_memory_enums_match_canonical_specification() -> None:
    assert {item.value for item in MemoryType} == {
        "decision",
        "constraint",
        "incident",
        "pattern",
        "pitfall",
        "dependency",
        "operational_knowledge",
    }
    assert {item.value for item in MemoryStatus} == {
        "pending",
        "active",
        "superseded",
        "deprecated",
        "rejected",
    }
    assert {item.value for item in MemoryScope} == {
        "personal",
        "repository",
        "organization",
    }
    assert {item.value for item in SourceRefType} == {
        "pull_request",
        "incident",
        "commit",
        "issue",
        "document",
        "manual_note",
    }


def test_metadata_registers_canonical_tables_and_indexes() -> None:
    tables = Base.metadata.tables
    assert set(tables.keys()) == {
        "memories",
        "memory_source_refs",
        "memory_embeddings",
        "memory_feedback",
    }

    memories_table = tables["memories"]
    expected_memory_cols = {
        "id",
        "repository_id",
        "service_name",
        "module_name",
        "title",
        "content",
        "memory_type",
        "scope",
        "status",
        "confidence",
        "tags",
        "scope_paths",
        "extra_metadata",
        "supersedes_memory_id",
        "created_by",
        "updated_by",
        "created_at",
        "updated_at",
    }
    assert expected_memory_cols.issubset(set(memories_table.columns.keys()))

    memory_indexes = {idx.name for idx in memories_table.indexes}
    assert {
        "ix_memories_repo_status_type",
        "ix_memories_repo_scope_service_module",
        "ix_memories_tags_gin",
        "ix_memories_scope_paths_gin",
        "ix_memories_created_at_desc",
    }.issubset(memory_indexes)

    embedding_indexes = {idx.name for idx in tables["memory_embeddings"].indexes}
    assert {"ix_memory_embeddings_model", "ix_memory_embeddings_hnsw_cosine"}.issubset(
        embedding_indexes
    )


def test_memory_id_alias_property() -> None:
    record = Memory(
        repository_id="org/repo",
        title="Use idempotency keys",
        content="All payment POST requests must include an Idempotency-Key header.",
        memory_type=MemoryType.CONSTRAINT.value,
        created_by="alice@example.com",
    )
    assert record.memory_id == record.id
    assert isinstance(MemorySourceReference.__tablename__, str)
    assert isinstance(MemoryEmbedding.__tablename__, str)
    assert {"source_references", "embeddings", "superseded_memory"}.issubset(
        set(inspect(Memory).mapper.relationships.keys())
    )


def test_create_db_engine_requires_database_url() -> None:
    settings = Settings(_env_file=None, database_url=None)
    with pytest.raises(ValueError, match="REPOMIND_DATABASE_URL"):
        create_db_engine(settings)


def test_alembic_offline_sql_generation(capsys: pytest.CaptureFixture[str]) -> None:
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head", sql=True)
    sql = capsys.readouterr().out

    assert "CREATE EXTENSION IF NOT EXISTS vector;" in sql
    assert "CREATE TABLE memories" in sql
    assert "CREATE TABLE memory_source_refs" in sql
    assert "CREATE TABLE memory_embeddings" in sql
    assert "USING hnsw (embedding vector_cosine_ops)" in sql
    assert "USING gin (tags)" in sql
