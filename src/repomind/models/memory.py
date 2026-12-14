"""SQLAlchemy ORM models for canonical memories, provenance, and vector embeddings."""

from __future__ import annotations

import uuid
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Double,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from repomind.db.base import Base, TimestampMixin
from repomind.schemas.enums import (
    EmbeddingStatus,
    FeedbackType,
    MemoryScope,
    MemoryStatus,
    MemoryType,
    SourceRefType,
)

DEFAULT_EMBEDDING_DIMENSIONS = 1536

_MEMORY_TYPE_VALUES = ", ".join(f"'{item.value}'" for item in MemoryType)
_MEMORY_STATUS_VALUES = ", ".join(f"'{item.value}'" for item in MemoryStatus)
_MEMORY_SCOPE_VALUES = ", ".join(f"'{item.value}'" for item in MemoryScope)
_SOURCE_REF_TYPE_VALUES = ", ".join(f"'{item.value}'" for item in SourceRefType)
_EMBEDDING_STATUS_VALUES = ", ".join(f"'{item.value}'" for item in EmbeddingStatus)
_FEEDBACK_TYPE_VALUES = ", ".join(f"'{item.value}'" for item in FeedbackType)


class Memory(TimestampMixin, Base):
    """Canonical engineering memory record (source of truth)."""

    __tablename__ = "memories"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    repository_id: Mapped[str] = mapped_column(String(255), nullable=False)
    service_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    module_name: Mapped[str | None] = mapped_column(String(128), nullable=True)

    title: Mapped[str] = mapped_column(String(300), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)

    memory_type: Mapped[str] = mapped_column(String(32), nullable=False)
    scope: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        server_default=text(f"'{MemoryScope.REPOSITORY.value}'"),
    )
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        server_default=text(f"'{MemoryStatus.PENDING.value}'"),
    )
    confidence: Mapped[float] = mapped_column(
        Double,
        nullable=False,
        server_default=text("1.0"),
    )

    tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'::text[]"),
        default=list,
    )
    scope_paths: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'::text[]"),
        default=list,
    )
    extra_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        default=dict,
    )

    supersedes_memory_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memories.id", ondelete="RESTRICT"),
        nullable=True,
        unique=True,
    )

    created_by: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Relationships
    source_references: Mapped[list[MemorySourceReference]] = relationship(
        back_populates="memory",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    embeddings: Mapped[list[MemoryEmbedding]] = relationship(
        back_populates="memory",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    superseded_memory: Mapped[Memory | None] = relationship(
        remote_side="Memory.id",
        foreign_keys=[supersedes_memory_id],
        uselist=False,
    )

    @property
    def memory_id(self) -> uuid.UUID:
        """Alias for the canonical primary key."""
        return self.id

    __table_args__ = (
        CheckConstraint(
            f"memory_type IN ({_MEMORY_TYPE_VALUES})",
            name="valid_memory_type",
        ),
        CheckConstraint(
            f"status IN ({_MEMORY_STATUS_VALUES})",
            name="valid_status",
        ),
        CheckConstraint(
            f"scope IN ({_MEMORY_SCOPE_VALUES})",
            name="valid_scope",
        ),
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="valid_confidence_range",
        ),
        CheckConstraint(
            "supersedes_memory_id IS NULL OR supersedes_memory_id <> id",
            name="no_self_supersession",
        ),
        CheckConstraint(
            "char_length(trim(title)) > 0 AND char_length(trim(content)) > 0",
            name="non_empty_title_and_content",
        ),
        # Primary repository + lifecycle + type filtering path
        Index(
            "ix_memories_repo_status_type",
            "repository_id",
            "status",
            "memory_type",
        ),
        # Repository + scope + service/module narrowing
        Index(
            "ix_memories_repo_scope_service_module",
            "repository_id",
            "scope",
            "service_name",
            "module_name",
        ),
        # GIN indexes for array overlap/containment queries
        Index("ix_memories_tags_gin", "tags", postgresql_using="gin"),
        Index("ix_memories_scope_paths_gin", "scope_paths", postgresql_using="gin"),
        Index("ix_memories_created_at_desc", text("created_at DESC")),
    )


class MemorySourceReference(TimestampMixin, Base):
    """Normalized provenance reference linking a memory to its engineering artifacts."""

    __tablename__ = "memory_source_refs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    memory_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memories.id", ondelete="CASCADE"),
        nullable=False,
    )
    ref_type: Mapped[str] = mapped_column(String(32), nullable=False)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    memory: Mapped[Memory] = relationship(back_populates="source_references")

    __table_args__ = (
        CheckConstraint(
            f"ref_type IN ({_SOURCE_REF_TYPE_VALUES})",
            name="valid_ref_type",
        ),
        CheckConstraint(
            "url IS NOT NULL OR commit_sha IS NOT NULL "
            "OR external_id IS NOT NULL OR description IS NOT NULL",
            name="at_least_one_reference_locator",
        ),
        Index("ix_memory_source_refs_memory_id", "memory_id"),
        Index("ix_memory_source_refs_commit_sha", "commit_sha"),
        Index("ix_memory_source_refs_external_id", "external_id"),
    )


class MemoryEmbedding(TimestampMixin, Base):
    """Vector retrieval index entry decoupled from canonical memory storage.

    Supports multiple embedding models per memory during model migrations/re-indexing.
    """

    __tablename__ = "memory_embeddings"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    memory_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memories.id", ondelete="CASCADE"),
        nullable=False,
    )
    embedding_model: Mapped[str] = mapped_column(String(128), nullable=False)
    provider: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        server_default=text("'google'"),
    )
    dimensions: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        server_default=text(f"'{EmbeddingStatus.PENDING.value}'"),
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(DEFAULT_EMBEDDING_DIMENSIONS),
        nullable=True,
    )

    memory: Mapped[Memory] = relationship(back_populates="embeddings")

    __table_args__ = (
        UniqueConstraint(
            "memory_id",
            "embedding_model",
            name="uq_memory_embeddings_memory_model",
        ),
        CheckConstraint("dimensions > 0", name="positive_dimensions"),
        CheckConstraint(
            f"status IN ({_EMBEDDING_STATUS_VALUES})",
            name="valid_embedding_status",
        ),
        CheckConstraint(
            "status <> 'ready' OR embedding IS NOT NULL",
            name="ready_requires_embedding",
        ),
        Index("ix_memory_embeddings_model", "embedding_model"),
        Index("ix_memory_embeddings_status_model", "status", "embedding_model"),
        Index(
            "ix_memory_embeddings_hnsw_cosine",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


class MemoryFeedback(TimestampMixin, Base):
    """Quality feedback reported against a memory without mutating the memory itself."""

    __tablename__ = "memory_feedback"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    memory_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memories.id", ondelete="CASCADE"),
        nullable=False,
    )
    repository_id: Mapped[str] = mapped_column(String(255), nullable=False)
    feedback_type: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    memory: Mapped[Memory] = relationship()

    __table_args__ = (
        CheckConstraint(
            f"feedback_type IN ({_FEEDBACK_TYPE_VALUES})",
            name="valid_feedback_type",
        ),
        Index("ix_memory_feedback_memory_id", "memory_id"),
        Index("ix_memory_feedback_repo_memory", "repository_id", "memory_id"),
    )
