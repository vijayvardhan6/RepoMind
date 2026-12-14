"""Add provider, generation status, and error tracking to memory_embeddings.

Revision ID: 0002_embedding_provider_status
Revises: 0001_initial_memory_schema
Create Date: 2026-12-14 17:20:00+05:30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "0002_embedding_provider_status"
down_revision: str | Sequence[str] | None = "0001_initial_memory_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add provider, status, and error_message columns and allow failed null vectors."""
    op.add_column(
        "memory_embeddings",
        sa.Column(
            "provider",
            sa.String(length=64),
            server_default=sa.text("'google'"),
            nullable=False,
        ),
    )
    op.add_column(
        "memory_embeddings",
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
    )
    op.add_column(
        "memory_embeddings",
        sa.Column("error_message", sa.Text(), nullable=True),
    )
    op.alter_column(
        "memory_embeddings",
        "embedding",
        existing_type=Vector(1536),
        nullable=True,
    )
    op.create_check_constraint(
        "valid_embedding_status",
        "memory_embeddings",
        "status IN ('pending', 'ready', 'failed')",
    )
    op.create_check_constraint(
        "ready_requires_embedding",
        "memory_embeddings",
        "status <> 'ready' OR embedding IS NOT NULL",
    )
    op.create_index(
        "ix_memory_embeddings_status_model",
        "memory_embeddings",
        ["status", "embedding_model"],
        unique=False,
    )


def downgrade() -> None:
    """Revert provider, status, and error tracking columns on memory_embeddings."""
    op.drop_index("ix_memory_embeddings_status_model", table_name="memory_embeddings")
    op.drop_constraint("ready_requires_embedding", "memory_embeddings", type_="check")
    op.drop_constraint("valid_embedding_status", "memory_embeddings", type_="check")
    op.alter_column(
        "memory_embeddings",
        "embedding",
        existing_type=Vector(1536),
        nullable=False,
    )
    op.drop_column("memory_embeddings", "error_message")
    op.drop_column("memory_embeddings", "status")
    op.drop_column("memory_embeddings", "provider")
