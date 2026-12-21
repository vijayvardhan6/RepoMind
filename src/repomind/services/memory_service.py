"""Application service layer for canonical memory CRUD and lifecycle operations."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from repomind.core.exceptions import (
    DomainValidationError,
    EmbeddingProviderError,
    InvalidLifecycleTransitionError,
    MemoryNotFoundError,
)
from repomind.models.memory import (
    Memory,
    MemoryEmbedding,
    MemoryFeedback,
    MemorySourceReference,
)
from repomind.schemas.enums import EmbeddingStatus, MemoryScope, MemoryStatus, MemoryType
from repomind.schemas.memory import (
    MemoryCreate,
    MemoryFeedbackCreate,
    MemoryListFilters,
    MemorySupersedeRequest,
    MemoryTransitionRequest,
    MemoryUpdate,
    SourceReferenceCreate,
    validate_repository_id,
)
from repomind.services.embedding_service import (
    EmbeddingService,
    build_embedding_text,
    compute_content_hash,
)
from repomind.services.lifecycle import (
    resolve_archive_target,
    validate_mutable_status,
    validate_provenance_for_status,
    validate_transition,
)

logger = logging.getLogger(__name__)


class MemoryRepositoryProtocol(Protocol):
    """Repository interface consumed by MemoryService."""

    async def create(self, memory: Memory) -> Memory: ...

    async def get_by_id(self, repository_id: str, memory_id: UUID) -> Memory | None: ...

    async def list_memories(
        self,
        repository_id: str,
        filters: MemoryListFilters,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Memory], int]: ...

    async def save(self, memory: Memory) -> Memory: ...

    async def replace_source_references(
        self,
        memory: Memory,
        new_references: list[MemorySourceReference],
    ) -> None: ...

    async def upsert_embedding(self, embedding_record: MemoryEmbedding) -> MemoryEmbedding: ...

    async def create_feedback(self, feedback: MemoryFeedback) -> MemoryFeedback: ...


def _normalize_repo_id(repository_id: str) -> str:
    try:
        return validate_repository_id(repository_id)
    except ValueError as exc:
        raise DomainValidationError(
            str(exc),
            details={"repository_id": repository_id},
        ) from exc


def _build_source_references(
    refs: list[SourceReferenceCreate],
) -> list[MemorySourceReference]:
    now = datetime.now(UTC)
    return [
        MemorySourceReference(
            ref_type=ref.ref_type.value,
            url=ref.url,
            commit_sha=ref.commit_sha,
            external_id=ref.external_id,
            description=ref.description,
            created_at=now,
            updated_at=now,
        )
        for ref in refs
    ]


def _format_source_ref_labels(refs: list[MemorySourceReference]) -> list[str]:
    labels: list[str] = []
    for ref in refs:
        parts = [ref.ref_type]
        if ref.external_id:
            parts.append(ref.external_id)
        if ref.description:
            parts.append(ref.description)
        elif ref.url:
            parts.append(ref.url)
        labels.append(" ".join(parts))
    return labels


class MemoryService:
    """Orchestrates memory validation, lifecycle rules, and repository persistence."""

    def __init__(
        self,
        repository: MemoryRepositoryProtocol,
        embedding_service: EmbeddingService | None = None,
    ) -> None:
        self._repo = repository
        self._embedding_service = embedding_service

    async def _build_embedding_record(
        self,
        *,
        title: str,
        memory_type: str,
        content: str,
        tags: list[str] | None = None,
        source_references: list[str] | None = None,
        memory_id: UUID | None = None,
    ) -> MemoryEmbedding | None:
        if self._embedding_service is None:
            return None
        now = datetime.now(UTC)
        text = build_embedding_text(
            title=title,
            memory_type=memory_type,
            content=content,
            tags=tags,
            source_references=source_references,
        )
        content_hash = compute_content_hash(text)
        try:
            content_hash, result = await self._embedding_service.generate_document_embedding(
                title=title,
                memory_type=memory_type,
                content=content,
                tags=tags,
                source_references=source_references,
            )
            return MemoryEmbedding(
                memory_id=memory_id,
                embedding_model=result.model,
                provider=result.provider,
                dimensions=result.dimensions,
                content_hash=content_hash,
                status=EmbeddingStatus.READY.value,
                error_message=None,
                embedding=result.vector,
                created_at=now,
                updated_at=now,
            )
        except EmbeddingProviderError as exc:
            logger.warning("Embedding generation failed (recording failed status): %s", exc)
            return MemoryEmbedding(
                memory_id=memory_id,
                embedding_model=self._embedding_service.model_name,
                provider=self._embedding_service.provider_name,
                dimensions=self._embedding_service.dimensions,
                content_hash=content_hash,
                status=EmbeddingStatus.FAILED.value,
                error_message=exc.message,
                embedding=None,
                created_at=now,
                updated_at=now,
            )

    async def create_memory(self, repository_id: str, payload: MemoryCreate) -> Memory:
        """Create a new memory in pending or active status."""
        normalized_repo_id = _normalize_repo_id(repository_id)
        if payload.repository_id is not None and payload.repository_id != normalized_repo_id:
            raise DomainValidationError(
                "Body repository_id does not match path repository_id.",
                details={
                    "path_repository_id": normalized_repo_id,
                    "body_repository_id": payload.repository_id,
                },
            )

        validate_provenance_for_status(payload.status, len(payload.source_references))

        now = datetime.now(UTC)
        memory = Memory(
            repository_id=normalized_repo_id,
            service_name=payload.service_name,
            module_name=payload.module_name,
            title=payload.title,
            content=payload.content,
            memory_type=payload.memory_type.value,
            scope=payload.scope.value,
            status=payload.status.value,
            confidence=payload.confidence,
            tags=list(payload.tags),
            scope_paths=list(payload.scope_paths),
            extra_metadata=dict(payload.extra_metadata),
            created_by=payload.created_by,
            created_at=now,
            updated_at=now,
            source_references=_build_source_references(payload.source_references),
        )
        embedding_record = await self._build_embedding_record(
            title=memory.title,
            memory_type=memory.memory_type,
            content=memory.content,
            tags=memory.tags,
            source_references=_format_source_ref_labels(memory.source_references),
        )
        if embedding_record is not None:
            memory.embeddings.append(embedding_record)

        created = await self._repo.create(memory)
        logger.info(
            "Created memory id=%s repo=%s status=%s",
            created.id,
            normalized_repo_id,
            created.status,
        )
        return created

    async def get_memory(self, repository_id: str, memory_id: UUID) -> Memory:
        """Retrieve a memory by ID within its repository scope."""
        normalized_repo_id = _normalize_repo_id(repository_id)
        memory = await self._repo.get_by_id(normalized_repo_id, memory_id)
        if memory is None:
            raise MemoryNotFoundError(
                f"Memory '{memory_id}' was not found in repository '{normalized_repo_id}'.",
                details={"repository_id": normalized_repo_id, "memory_id": str(memory_id)},
            )
        return memory

    async def list_memories(
        self,
        repository_id: str,
        filters: MemoryListFilters,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Memory], int]:
        """List memories for a repository with pagination and metadata filters."""
        normalized_repo_id = _normalize_repo_id(repository_id)
        return await self._repo.list_memories(
            normalized_repo_id,
            filters,
            limit=limit,
            offset=offset,
        )

    async def update_memory(
        self,
        repository_id: str,
        memory_id: UUID,
        payload: MemoryUpdate,
    ) -> Memory:
        """Update mutable fields of a memory while preserving provenance by default."""
        memory = await self.get_memory(repository_id, memory_id)
        current_status = MemoryStatus(memory.status)
        validate_mutable_status(current_status)

        if payload.source_references is not None:
            validate_provenance_for_status(current_status, len(payload.source_references))

        previous_embedding_text = build_embedding_text(
            title=memory.title,
            memory_type=memory.memory_type,
            content=memory.content,
            tags=memory.tags,
            source_references=_format_source_ref_labels(memory.source_references),
        )

        if payload.title is not None:
            memory.title = payload.title
        if payload.content is not None:
            memory.content = payload.content
        if payload.memory_type is not None:
            memory.memory_type = payload.memory_type.value
        if payload.scope is not None:
            memory.scope = payload.scope.value
        if payload.service_name is not None:
            memory.service_name = payload.service_name
        if payload.module_name is not None:
            memory.module_name = payload.module_name
        if payload.scope_paths is not None:
            memory.scope_paths = list(payload.scope_paths)
        if payload.tags is not None:
            memory.tags = list(payload.tags)
        if payload.confidence is not None:
            memory.confidence = payload.confidence
        if payload.extra_metadata is not None:
            memory.extra_metadata = dict(payload.extra_metadata)

        if payload.source_references is not None:
            await self._repo.replace_source_references(
                memory,
                _build_source_references(payload.source_references),
            )

        memory.updated_by = payload.updated_by
        memory.updated_at = datetime.now(UTC)

        new_ref_labels = _format_source_ref_labels(memory.source_references)
        new_embedding_text = build_embedding_text(
            title=memory.title,
            memory_type=memory.memory_type,
            content=memory.content,
            tags=memory.tags,
            source_references=new_ref_labels,
        )
        if new_embedding_text != previous_embedding_text:
            embedding_record = await self._build_embedding_record(
                memory_id=memory.id,
                title=memory.title,
                memory_type=memory.memory_type,
                content=memory.content,
                tags=memory.tags,
                source_references=new_ref_labels,
            )
            if embedding_record is not None:
                await self._repo.upsert_embedding(embedding_record)

        return await self._repo.save(memory)

    async def transition_memory(
        self,
        repository_id: str,
        memory_id: UUID,
        payload: MemoryTransitionRequest,
    ) -> Memory:
        """Transition a memory between allowed lifecycle states."""
        memory = await self.get_memory(repository_id, memory_id)
        current_status = MemoryStatus(memory.status)

        if payload.target_status == MemoryStatus.SUPERSEDED:
            raise InvalidLifecycleTransitionError(
                "Use the supersede endpoint to mark a memory as 'superseded' with a replacement.",
                details={
                    "current_status": current_status.value,
                    "target_status": payload.target_status.value,
                },
            )

        validate_transition(current_status, payload.target_status)
        validate_provenance_for_status(payload.target_status, len(memory.source_references))

        memory.status = payload.target_status.value
        memory.updated_by = payload.updated_by
        memory.updated_at = datetime.now(UTC)

        updated = await self._repo.save(memory)
        logger.info(
            "Transitioned memory id=%s from=%s to=%s reason=%s",
            memory.id,
            current_status.value,
            payload.target_status.value,
            payload.reason,
        )
        return updated

    async def archive_memory(
        self,
        repository_id: str,
        memory_id: UUID,
        *,
        updated_by: str | None = None,
    ) -> Memory:
        """Archive a memory according to lifecycle rules (active->deprecated, pending->rejected)."""
        memory = await self.get_memory(repository_id, memory_id)
        current_status = MemoryStatus(memory.status)
        target_status = resolve_archive_target(current_status)

        if updated_by is not None:
            cleaned_actor = updated_by.strip()
            if not cleaned_actor:
                raise DomainValidationError("updated_by must not be blank when provided.")
            memory.updated_by = cleaned_actor
        elif memory.updated_by is None:
            memory.updated_by = memory.created_by

        memory.status = target_status.value
        memory.updated_at = datetime.now(UTC)
        archived = await self._repo.save(memory)
        logger.info(
            "Archived memory id=%s from=%s to=%s",
            memory.id,
            current_status.value,
            target_status.value,
        )
        return archived

    async def supersede_memory(
        self,
        repository_id: str,
        memory_id: UUID,
        payload: MemorySupersedeRequest,
    ) -> Memory:
        """Atomically mark an active memory superseded and create its active replacement."""
        existing = await self.get_memory(repository_id, memory_id)
        current_status = MemoryStatus(existing.status)
        validate_transition(current_status, MemoryStatus.SUPERSEDED)
        validate_provenance_for_status(MemoryStatus.ACTIVE, len(payload.source_references))

        now = datetime.now(UTC)
        existing.status = MemoryStatus.SUPERSEDED.value
        existing.updated_by = payload.created_by
        existing.updated_at = now
        await self._repo.save(existing)

        replacement = Memory(
            repository_id=existing.repository_id,
            service_name=(
                payload.service_name
                if payload.service_name is not None
                else existing.service_name
            ),
            module_name=(
                payload.module_name
                if payload.module_name is not None
                else existing.module_name
            ),
            title=payload.title,
            content=payload.content,
            memory_type=(payload.memory_type or MemoryType(existing.memory_type)).value,
            scope=(payload.scope or MemoryScope(existing.scope)).value,
            status=MemoryStatus.ACTIVE.value,
            confidence=payload.confidence,
            tags=list(payload.tags) if payload.tags is not None else list(existing.tags),
            scope_paths=(
                list(payload.scope_paths)
                if payload.scope_paths is not None
                else list(existing.scope_paths)
            ),
            extra_metadata=dict(payload.extra_metadata),
            supersedes_memory_id=existing.id,
            created_by=payload.created_by,
            created_at=now,
            updated_at=now,
            source_references=_build_source_references(payload.source_references),
        )
        embedding_record = await self._build_embedding_record(
            title=replacement.title,
            memory_type=replacement.memory_type,
            content=replacement.content,
            tags=replacement.tags,
            source_references=_format_source_ref_labels(replacement.source_references),
        )
        if embedding_record is not None:
            replacement.embeddings.append(embedding_record)

        created = await self._repo.create(replacement)
        logger.info(
            "Superseded memory old_id=%s new_id=%s repo=%s",
            existing.id,
            created.id,
            existing.repository_id,
        )
        return created

    async def report_feedback(
        self,
        repository_id: str,
        memory_id: UUID,
        payload: MemoryFeedbackCreate,
    ) -> MemoryFeedback:
        """Record quality feedback for a memory without modifying or deleting it."""
        memory = await self.get_memory(repository_id, memory_id)
        now = datetime.now(UTC)
        feedback = MemoryFeedback(
            memory_id=memory.id,
            repository_id=memory.repository_id,
            feedback_type=payload.feedback_type.value,
            description=payload.description,
            created_at=now,
            updated_at=now,
        )
        created = await self._repo.create_feedback(feedback)
        logger.info(
            "Recorded feedback id=%s memory_id=%s repo=%s type=%s",
            created.id,
            memory.id,
            memory.repository_id,
            created.feedback_type,
        )
        return created
