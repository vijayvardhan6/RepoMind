"""Add memory_feedback table for recording quality feedback without mutating memories.

Revision ID: 0003_memory_feedback
Revises: 0002_embedding_provider_status
Create Date: 2026-12-14 21:30:00+05:30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_memory_feedback"
down_revision: str | Sequence[str] | None = "0002_embedding_provider_status"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create memory_feedback table with foreign key, check constraint, and indexes."""
    op.create_table(
        "memory_feedback",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("memory_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("repository_id", sa.String(length=255), nullable=False),
        sa.Column("feedback_type", sa.String(length=32), nullable=False),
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
        sa.CheckConstraint(
            "feedback_type IN ('stale', 'irrelevant', 'incorrect', 'conflicting')",
            name="valid_feedback_type",
        ),
        sa.ForeignKeyConstraint(
            ["memory_id"],
            ["memories.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_memory_feedback_memory_id", "memory_feedback", ["memory_id"], unique=False)
    op.create_index(
        "ix_memory_feedback_repo_memory",
        "memory_feedback",
        ["repository_id", "memory_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop memory_feedback table."""
    op.drop_index("ix_memory_feedback_repo_memory", table_name="memory_feedback")
    op.drop_index("ix_memory_feedback_memory_id", table_name="memory_feedback")
    op.drop_table("memory_feedback")
