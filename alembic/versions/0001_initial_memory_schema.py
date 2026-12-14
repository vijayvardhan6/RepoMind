"""Initial canonical memory schema with pgvector support.

Revision ID: 0001_initial_memory_schema
Revises:
Create Date: 2026-12-14 16:00:00+05:30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_memory_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create pgvector extension, canonical memory tables, constraints, and indexes."""
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "memories",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("repository_id", sa.String(length=255), nullable=False),
        sa.Column("service_name", sa.String(length=128), nullable=True),
        sa.Column("module_name", sa.String(length=128), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("memory_type", sa.String(length=32), nullable=False),
        sa.Column(
            "scope",
            sa.String(length=32),
            server_default=sa.text("'repository'"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "confidence",
            sa.Double(),
            server_default=sa.text("1.0"),
            nullable=False,
        ),
        sa.Column(
            "tags",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column(
            "scope_paths",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column(
            "extra_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("supersedes_memory_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_by", sa.String(length=255), nullable=False),
        sa.Column("updated_by", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_memories"),
        sa.ForeignKeyConstraint(
            ["supersedes_memory_id"],
            ["memories.id"],
            name="fk_memories_supersedes_memory_id_memories",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("supersedes_memory_id", name="uq_memories_supersedes_memory_id"),
        sa.CheckConstraint(
            "memory_type IN ('decision', 'constraint', 'incident', 'pattern', "
            "'pitfall', 'dependency', 'operational_knowledge')",
            name="valid_memory_type",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'active', 'superseded', 'deprecated', 'rejected')",
            name="valid_status",
        ),
        sa.CheckConstraint(
            "scope IN ('personal', 'repository', 'organization')",
            name="valid_scope",
        ),
        sa.CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="valid_confidence_range",
        ),
        sa.CheckConstraint(
            "supersedes_memory_id IS NULL OR supersedes_memory_id <> id",
            name="no_self_supersession",
        ),
        sa.CheckConstraint(
            "char_length(trim(title)) > 0 AND char_length(trim(content)) > 0",
            name="non_empty_title_and_content",
        ),
    )
    op.create_index(
        "ix_memories_repo_status_type",
        "memories",
        ["repository_id", "status", "memory_type"],
        unique=False,
    )
    op.create_index(
        "ix_memories_repo_scope_service_module",
        "memories",
        ["repository_id", "scope", "service_name", "module_name"],
        unique=False,
    )
    op.create_index(
        "ix_memories_tags_gin",
        "memories",
        ["tags"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_memories_scope_paths_gin",
        "memories",
        ["scope_paths"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_memories_created_at_desc",
        "memories",
        [sa.text("created_at DESC")],
        unique=False,
    )

    op.create_table(
        "memory_source_refs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("memory_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ref_type", sa.String(length=32), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("commit_sha", sa.String(length=64), nullable=True),
        sa.Column("external_id", sa.String(length=255), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_memory_source_refs"),
        sa.ForeignKeyConstraint(
            ["memory_id"],
            ["memories.id"],
            name="fk_memory_source_refs_memory_id_memories",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "ref_type IN ('pull_request', 'incident', 'commit', 'issue', "
            "'document', 'manual_note')",
            name="valid_ref_type",
        ),
        sa.CheckConstraint(
            "url IS NOT NULL OR commit_sha IS NOT NULL "
            "OR external_id IS NOT NULL OR description IS NOT NULL",
            name="at_least_one_reference_locator",
        ),
    )
    op.create_index(
        "ix_memory_source_refs_memory_id",
        "memory_source_refs",
        ["memory_id"],
        unique=False,
    )
    op.create_index(
        "ix_memory_source_refs_commit_sha",
        "memory_source_refs",
        ["commit_sha"],
        unique=False,
    )
    op.create_index(
        "ix_memory_source_refs_external_id",
        "memory_source_refs",
        ["external_id"],
        unique=False,
    )

    op.create_table(
        "memory_embeddings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("memory_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("embedding_model", sa.String(length=128), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("embedding", Vector(1536), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_memory_embeddings"),
        sa.ForeignKeyConstraint(
            ["memory_id"],
            ["memories.id"],
            name="fk_memory_embeddings_memory_id_memories",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "memory_id",
            "embedding_model",
            name="uq_memory_embeddings_memory_model",
        ),
        sa.CheckConstraint("dimensions > 0", name="positive_dimensions"),
    )
    op.create_index(
        "ix_memory_embeddings_model",
        "memory_embeddings",
        ["embedding_model"],
        unique=False,
    )
    op.create_index(
        "ix_memory_embeddings_hnsw_cosine",
        "memory_embeddings",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )


def downgrade() -> None:
    """Drop canonical memory tables and indexes."""
    op.drop_index("ix_memory_embeddings_hnsw_cosine", table_name="memory_embeddings")
    op.drop_index("ix_memory_embeddings_model", table_name="memory_embeddings")
    op.drop_table("memory_embeddings")

    op.drop_index("ix_memory_source_refs_external_id", table_name="memory_source_refs")
    op.drop_index("ix_memory_source_refs_commit_sha", table_name="memory_source_refs")
    op.drop_index("ix_memory_source_refs_memory_id", table_name="memory_source_refs")
    op.drop_table("memory_source_refs")

    op.drop_index("ix_memories_created_at_desc", table_name="memories")
    op.drop_index("ix_memories_scope_paths_gin", table_name="memories")
    op.drop_index("ix_memories_tags_gin", table_name="memories")
    op.drop_index("ix_memories_repo_scope_service_module", table_name="memories")
    op.drop_index("ix_memories_repo_status_type", table_name="memories")
    op.drop_table("memories")
