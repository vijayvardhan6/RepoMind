"""Unit tests for MemoryService using an in-memory fake repository."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from repomind.core.exceptions import (
    DomainValidationError,
    InvalidLifecycleTransitionError,
    MemoryNotFoundError,
    ProvenanceRequiredError,
)
from repomind.models.memory import Memory, MemorySourceReference
from repomind.schemas.enums import MemoryScope, MemoryStatus, MemoryType, SourceRefType
from repomind.schemas.memory import (
    MemoryCreate,
    MemoryListFilters,
    MemorySupersedeRequest,
    MemoryTransitionRequest,
    MemoryUpdate,
    SourceReferenceCreate,
)
from repomind.services.memory_service import MemoryService


class InMemoryRepository:
    """In-memory fake implementing MemoryRepositoryProtocol for fast unit tests."""

    def __init__(self) -> None:
        self.items: dict[uuid.UUID, Memory] = {}

    async def create(self, memory: Memory) -> Memory:
        if memory.id is None:
            memory.id = uuid.uuid4()
        now = datetime.now(UTC)
        memory.created_at = memory.created_at or now
        memory.updated_at = memory.updated_at or now
        for ref in memory.source_references:
            if ref.id is None:
                ref.id = uuid.uuid4()
            ref.memory_id = memory.id
            ref.created_at = ref.created_at or now
            ref.updated_at = ref.updated_at or now
        self.items[memory.id] = memory
        return memory

    async def get_by_id(self, repository_id: str, memory_id: uuid.UUID) -> Memory | None:
        memory = self.items.get(memory_id)
        if memory is None or memory.repository_id != repository_id:
            return None
        return memory

    async def list_memories(
        self,
        repository_id: str,
        filters: MemoryListFilters,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Memory], int]:
        results = [m for m in self.items.values() if m.repository_id == repository_id]
        if filters.statuses:
            allowed = {s.value for s in filters.statuses}
            results = [m for m in results if m.status in allowed]
        if filters.memory_types:
            allowed_types = {t.value for t in filters.memory_types}
            results = [m for m in results if m.memory_type in allowed_types]
        if filters.scope is not None:
            results = [m for m in results if m.scope == filters.scope.value]
        if filters.service_name is not None:
            results = [m for m in results if m.service_name == filters.service_name]
        if filters.module_name is not None:
            results = [m for m in results if m.module_name == filters.module_name]
        if filters.created_by is not None:
            results = [m for m in results if m.created_by == filters.created_by]
        if filters.min_confidence is not None:
            results = [m for m in results if m.confidence >= filters.min_confidence]
        if filters.tags:
            tag_set = set(filters.tags)
            results = [m for m in results if tag_set.intersection(m.tags)]
        if filters.scope_paths:
            path_set = set(filters.scope_paths)
            results = [m for m in results if path_set.intersection(m.scope_paths)]

        results.sort(key=lambda m: (m.created_at, m.id), reverse=True)
        total = len(results)
        return results[offset : offset + limit], total

    async def save(self, memory: Memory) -> Memory:
        self.items[memory.id] = memory
        return memory

    async def replace_source_references(
        self,
        memory: Memory,
        new_references: list[MemorySourceReference],
    ) -> None:
        now = datetime.now(UTC)
        for ref in new_references:
            if ref.id is None:
                ref.id = uuid.uuid4()
            ref.memory_id = memory.id
            ref.created_at = ref.created_at or now
            ref.updated_at = ref.updated_at or now
        memory.source_references = list(new_references)


def _ref() -> SourceReferenceCreate:
    return SourceReferenceCreate(
        ref_type=SourceRefType.PULL_REQUEST,
        external_id="PR-123",
        url="https://github.com/acme/payments/pull/123",
    )


async def test_create_and_get_memory_respects_repo_isolation() -> None:
    service = MemoryService(InMemoryRepository())
    created = await service.create_memory(
        "acme/payments",
        MemoryCreate(
            title="Reuse idempotency key",
            content="Retries must reuse the original idempotency key.",
            memory_type=MemoryType.CONSTRAINT,
            status=MemoryStatus.ACTIVE,
            source_references=[_ref()],
            created_by="alice@acme.dev",
        ),
    )
    fetched = await service.get_memory("acme/payments", created.id)
    assert fetched.id == created.id
    assert len(fetched.source_references) == 1

    with pytest.raises(MemoryNotFoundError):
        await service.get_memory("acme/orders", created.id)


async def test_create_active_without_provenance_fails() -> None:
    service = MemoryService(InMemoryRepository())
    with pytest.raises(ProvenanceRequiredError):
        await service.create_memory(
            "acme/payments",
            MemoryCreate(
                title="Missing proof",
                content="Should not activate without provenance.",
                memory_type=MemoryType.DECISION,
                status=MemoryStatus.ACTIVE,
                source_references=[],
                created_by="alice@acme.dev",
            ),
        )


async def test_create_rejects_mismatched_repository_id() -> None:
    service = MemoryService(InMemoryRepository())
    with pytest.raises(DomainValidationError):
        await service.create_memory(
            "acme/payments",
            MemoryCreate(
                repository_id="acme/other",
                title="Mismatch",
                content="Body",
                memory_type=MemoryType.DECISION,
                created_by="alice@acme.dev",
            ),
        )


async def test_update_preserves_provenance_and_updates_timestamp() -> None:
    service = MemoryService(InMemoryRepository())
    created = await service.create_memory(
        "acme/payments",
        MemoryCreate(
            title="Initial title",
            content="Initial content",
            memory_type=MemoryType.PATTERN,
            status=MemoryStatus.ACTIVE,
            tags=["payments"],
            source_references=[_ref()],
            created_by="alice@acme.dev",
        ),
    )
    original_created_at = created.created_at
    original_updated_at = created.updated_at

    updated = await service.update_memory(
        "acme/payments",
        created.id,
        MemoryUpdate(
            title="Updated title",
            tags=["payments", "retry"],
            updated_by="bob@acme.dev",
        ),
    )
    assert updated.title == "Updated title"
    assert updated.tags == ["payments", "retry"]
    assert updated.updated_by == "bob@acme.dev"
    assert updated.created_at == original_created_at
    assert updated.updated_at >= original_updated_at
    assert len(updated.source_references) == 1
    assert updated.source_references[0].external_id == "PR-123"


async def test_update_active_memory_cannot_clear_provenance() -> None:
    service = MemoryService(InMemoryRepository())
    created = await service.create_memory(
        "acme/payments",
        MemoryCreate(
            title="Active memory",
            content="Has provenance",
            memory_type=MemoryType.CONSTRAINT,
            status=MemoryStatus.ACTIVE,
            source_references=[_ref()],
            created_by="alice@acme.dev",
        ),
    )
    with pytest.raises(ProvenanceRequiredError):
        await service.update_memory(
            "acme/payments",
            created.id,
            MemoryUpdate(source_references=[], updated_by="bob@acme.dev"),
        )


async def test_transition_and_archive_lifecycle() -> None:
    service = MemoryService(InMemoryRepository())
    pending = await service.create_memory(
        "acme/payments",
        MemoryCreate(
            title="Pending note",
            content="Needs review.",
            memory_type=MemoryType.PITFALL,
            status=MemoryStatus.PENDING,
            created_by="alice@acme.dev",
        ),
    )
    # Cannot activate without provenance
    with pytest.raises(ProvenanceRequiredError):
        await service.transition_memory(
            "acme/payments",
            pending.id,
            MemoryTransitionRequest(target_status=MemoryStatus.ACTIVE, updated_by="bob@acme.dev"),
        )

    # Add provenance then activate
    await service.update_memory(
        "acme/payments",
        pending.id,
        MemoryUpdate(source_references=[_ref()], updated_by="bob@acme.dev"),
    )
    active = await service.transition_memory(
        "acme/payments",
        pending.id,
        MemoryTransitionRequest(target_status=MemoryStatus.ACTIVE, updated_by="bob@acme.dev"),
    )
    assert active.status == MemoryStatus.ACTIVE.value

    # Archive active -> deprecated
    archived = await service.archive_memory("acme/payments", active.id, updated_by="bob@acme.dev")
    assert archived.status == MemoryStatus.DEPRECATED.value

    # Archiving again fails
    with pytest.raises(InvalidLifecycleTransitionError):
        await service.archive_memory("acme/payments", active.id, updated_by="bob@acme.dev")


async def test_supersede_memory_atomically_links_replacement() -> None:
    service = MemoryService(InMemoryRepository())
    old = await service.create_memory(
        "acme/payments",
        MemoryCreate(
            title="Sync checkout",
            content="Checkout uses synchronous calls.",
            memory_type=MemoryType.DECISION,
            scope=MemoryScope.REPOSITORY,
            service_name="checkout",
            tags=["checkout"],
            status=MemoryStatus.ACTIVE,
            source_references=[_ref()],
            created_by="alice@acme.dev",
        ),
    )

    replacement = await service.supersede_memory(
        "acme/payments",
        old.id,
        MemorySupersedeRequest(
            title="Async checkout",
            content="Checkout migrated to async event queue.",
            source_references=[
                SourceReferenceCreate(
                    ref_type=SourceRefType.PULL_REQUEST,
                    external_id="PR-999",
                )
            ],
            created_by="bob@acme.dev",
        ),
    )
    assert replacement.status == MemoryStatus.ACTIVE.value
    assert replacement.supersedes_memory_id == old.id
    assert replacement.service_name == "checkout"
    assert replacement.tags == ["checkout"]

    reloaded_old = await service.get_memory("acme/payments", old.id)
    assert reloaded_old.status == MemoryStatus.SUPERSEDED.value

    # Cannot supersede an already superseded memory
    with pytest.raises(InvalidLifecycleTransitionError):
        await service.supersede_memory(
            "acme/payments",
            old.id,
            MemorySupersedeRequest(
                title="Another",
                content="Should fail",
                source_references=[_ref()],
                created_by="bob@acme.dev",
            ),
        )
