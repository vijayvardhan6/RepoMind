"""SQLAlchemy repository for canonical memory persistence and querying."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from repomind.models.memory import (
    Memory,
    MemoryEmbedding,
    MemoryFeedback,
    MemorySourceReference,
)
from repomind.schemas.enums import EmbeddingStatus, MemoryStatus
from repomind.schemas.memory import MemoryListFilters
from repomind.schemas.search import SemanticSearchRequest


class MemoryRepository:
    """Repository encapsulating all SQLAlchemy operations for Memory records."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, memory: Memory) -> Memory:
        """Persist a new Memory record with its attached source references."""
        self._session.add(memory)
        await self._session.flush()
        loaded = await self.get_by_id(memory.repository_id, memory.id)
        return loaded if loaded is not None else memory

    async def get_by_id(self, repository_id: str, memory_id: UUID) -> Memory | None:
        """Fetch a single Memory scoped by repository_id, eager-loading provenance."""
        stmt = (
            select(Memory)
            .where(Memory.repository_id == repository_id, Memory.id == memory_id)
            .options(selectinload(Memory.source_references))
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_memories(
        self,
        repository_id: str,
        filters: MemoryListFilters,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Memory], int]:
        """List memories in a repository with metadata filters and pagination."""
        conditions = [Memory.repository_id == repository_id]

        if filters.statuses:
            conditions.append(Memory.status.in_([s.value for s in filters.statuses]))
        if filters.memory_types:
            conditions.append(Memory.memory_type.in_([t.value for t in filters.memory_types]))
        if filters.scope is not None:
            conditions.append(Memory.scope == filters.scope.value)
        if filters.service_name is not None:
            conditions.append(Memory.service_name == filters.service_name)
        if filters.module_name is not None:
            conditions.append(Memory.module_name == filters.module_name)
        if filters.created_by is not None:
            conditions.append(Memory.created_by == filters.created_by)
        if filters.min_confidence is not None:
            conditions.append(Memory.confidence >= filters.min_confidence)
        if filters.tags:
            conditions.append(Memory.tags.overlap(filters.tags))
        if filters.scope_paths:
            conditions.append(Memory.scope_paths.overlap(filters.scope_paths))

        count_stmt = select(func.count(Memory.id)).where(*conditions)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        items_stmt = (
            select(Memory)
            .where(*conditions)
            .options(selectinload(Memory.source_references))
            .order_by(Memory.created_at.desc(), Memory.id.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self._session.execute(items_stmt)).scalars().all())
        return items, total

    async def save(self, memory: Memory) -> Memory:
        """Flush changes on an existing Memory and return the refreshed instance."""
        await self._session.flush()
        loaded = await self.get_by_id(memory.repository_id, memory.id)
        return loaded if loaded is not None else memory

    async def replace_source_references(
        self,
        memory: Memory,
        new_references: list[MemorySourceReference],
    ) -> None:
        """Replace provenance references on a Memory within the current transaction."""
        memory.source_references.clear()
        await self._session.flush()
        memory.source_references.extend(new_references)
        await self._session.flush()

    async def upsert_embedding(self, embedding_record: MemoryEmbedding) -> MemoryEmbedding:
        """Insert or update a MemoryEmbedding for (memory_id, embedding_model)."""
        stmt = select(MemoryEmbedding).where(
            MemoryEmbedding.memory_id == embedding_record.memory_id,
            MemoryEmbedding.embedding_model == embedding_record.embedding_model,
        )
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        if existing is None:
            self._session.add(embedding_record)
            await self._session.flush()
            return embedding_record

        existing.provider = embedding_record.provider
        existing.dimensions = embedding_record.dimensions
        existing.content_hash = embedding_record.content_hash
        existing.status = embedding_record.status
        existing.error_message = embedding_record.error_message
        existing.embedding = embedding_record.embedding
        existing.updated_at = embedding_record.updated_at
        await self._session.flush()
        return existing

    async def search_semantic(
        self,
        *,
        repository_id: str,
        query_vector: list[float],
        embedding_provider: str,
        embedding_model: str,
        filters: SemanticSearchRequest,
    ) -> list[tuple[Memory, float]]:
        """Perform pgvector cosine similarity search with SQL-level metadata filters."""
        distance = MemoryEmbedding.embedding.cosine_distance(query_vector)
        similarity = (1.0 - distance).label("similarity")

        conditions = [
            Memory.repository_id == repository_id,
            MemoryEmbedding.status == EmbeddingStatus.READY.value,
            MemoryEmbedding.embedding.is_not(None),
            MemoryEmbedding.provider == embedding_provider,
            MemoryEmbedding.embedding_model == embedding_model,
            distance <= (1.0 - filters.min_similarity),
        ]

        if filters.status:
            conditions.append(Memory.status.in_([s.value for s in filters.status]))
        else:
            conditions.append(
                Memory.status.notin_(
                    [
                        MemoryStatus.REJECTED.value,
                        MemoryStatus.DEPRECATED.value,
                        MemoryStatus.SUPERSEDED.value,
                    ]
                )
            )

        if filters.memory_type:
            conditions.append(Memory.memory_type.in_([t.value for t in filters.memory_type]))
        if filters.scope is not None:
            conditions.append(Memory.scope == filters.scope.value)
        if filters.service_name is not None:
            conditions.append(Memory.service_name == filters.service_name)
        if filters.module_name is not None:
            conditions.append(Memory.module_name == filters.module_name)
        if filters.tags:
            conditions.append(Memory.tags.overlap(filters.tags))

        stmt = (
            select(Memory, similarity)
            .join(MemoryEmbedding, MemoryEmbedding.memory_id == Memory.id)
            .where(*conditions)
            .options(selectinload(Memory.source_references))
            .order_by(distance.asc())
            .limit(filters.top_k)
        )
        rows = (await self._session.execute(stmt)).all()
        return [
            (memory, max(0.0, min(1.0, float(score))))
            for memory, score in rows
        ]

    async def create_feedback(self, feedback: MemoryFeedback) -> MemoryFeedback:
        """Persist a MemoryFeedback record without modifying the target memory."""
        self._session.add(feedback)
        await self._session.flush()
        return feedback
