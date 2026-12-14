"""FastAPI v1 endpoints for repository-scoped memory management."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from repomind.api.deps import get_memory_service
from repomind.schemas.common import ErrorResponse, PaginatedResponse
from repomind.schemas.enums import MemoryScope, MemoryStatus, MemoryType
from repomind.schemas.memory import (
    MemoryCreate,
    MemoryListFilters,
    MemoryResponse,
    MemorySupersedeRequest,
    MemoryTransitionRequest,
    MemoryUpdate,
)
from repomind.services.memory_service import MemoryService

router = APIRouter(
    prefix="/repositories/{repository_id:path}/memories",
    tags=["memories"],
    responses={
        404: {"model": ErrorResponse, "description": "Memory not found in repository"},
        409: {
            "model": ErrorResponse,
            "description": "Invalid lifecycle transition or state conflict",
        },
        422: {"model": ErrorResponse, "description": "Validation or provenance error"},
    },
)


@router.post(
    "",
    response_model=MemoryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a memory",
    description=(
        "Create a new canonical engineering memory in 'pending' or 'active' status. "
        "Active memories require at least one source reference."
    ),
)
async def create_memory(
    repository_id: str,
    payload: MemoryCreate,
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> MemoryResponse:
    """Create a new memory scoped to the given repository."""
    memory = await service.create_memory(repository_id, payload)
    return MemoryResponse.model_validate(memory)


@router.get(
    "",
    response_model=PaginatedResponse[MemoryResponse],
    summary="List memories with pagination and filters",
    description=(
        "Retrieve a paginated list of memories for a repository with optional metadata filters."
    ),
)
async def list_memories(
    repository_id: str,
    service: Annotated[MemoryService, Depends(get_memory_service)],
    limit: Annotated[int, Query(ge=1, le=100, description="Maximum items per page")] = 20,
    offset: Annotated[int, Query(ge=0, description="Number of items to skip")] = 0,
    status_filter: Annotated[
        list[MemoryStatus] | None,
        Query(alias="status", description="Filter by one or more lifecycle statuses"),
    ] = None,
    memory_type: Annotated[
        list[MemoryType] | None,
        Query(description="Filter by one or more memory types"),
    ] = None,
    scope: Annotated[MemoryScope | None, Query(description="Filter by visibility scope")] = None,
    service_name: Annotated[str | None, Query(description="Filter by service name")] = None,
    module_name: Annotated[str | None, Query(description="Filter by module name")] = None,
    tag: Annotated[
        list[str] | None,
        Query(description="Filter by memories matching any of the given tags"),
    ] = None,
    scope_path: Annotated[
        list[str] | None,
        Query(description="Filter by memories matching any of the given scope paths"),
    ] = None,
    created_by: Annotated[str | None, Query(description="Filter by creator identifier")] = None,
    min_confidence: Annotated[
        float | None,
        Query(ge=0.0, le=1.0, description="Minimum confidence score"),
    ] = None,
) -> PaginatedResponse[MemoryResponse]:
    """List repository memories with pagination and metadata filtering."""
    filters = MemoryListFilters(
        statuses=status_filter,
        memory_types=memory_type,
        scope=scope,
        service_name=service_name,
        module_name=module_name,
        tags=tag,
        scope_paths=scope_path,
        created_by=created_by,
        min_confidence=min_confidence,
    )
    items, total = await service.list_memories(
        repository_id,
        filters,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[MemoryResponse](
        items=[MemoryResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{memory_id}",
    response_model=MemoryResponse,
    summary="Retrieve a memory by ID",
    description="Fetch a single memory with its source provenance references.",
)
async def get_memory(
    repository_id: str,
    memory_id: UUID,
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> MemoryResponse:
    """Retrieve a single memory by ID within the given repository."""
    memory = await service.get_memory(repository_id, memory_id)
    return MemoryResponse.model_validate(memory)


@router.patch(
    "/{memory_id}",
    response_model=MemoryResponse,
    summary="Update a memory",
    description=(
        "Partially update a pending or active memory. "
        "Existing provenance references are preserved unless "
        "source_references is explicitly supplied."
    ),
)
async def update_memory(
    repository_id: str,
    memory_id: UUID,
    payload: MemoryUpdate,
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> MemoryResponse:
    """Update a mutable memory while preserving provenance when omitted."""
    memory = await service.update_memory(repository_id, memory_id, payload)
    return MemoryResponse.model_validate(memory)


@router.delete(
    "/{memory_id}",
    response_model=MemoryResponse,
    summary="Archive a memory",
    description=(
        "Archive a memory according to the approved lifecycle design: "
        "active memories transition to 'deprecated' and pending memories transition to 'rejected'."
    ),
)
async def archive_memory(
    repository_id: str,
    memory_id: UUID,
    service: Annotated[MemoryService, Depends(get_memory_service)],
    updated_by: Annotated[
        str | None,
        Query(description="Actor performing the archive operation"),
    ] = None,
) -> MemoryResponse:
    """Archive a memory via lifecycle transition rather than hard deletion."""
    memory = await service.archive_memory(repository_id, memory_id, updated_by=updated_by)
    return MemoryResponse.model_validate(memory)


@router.post(
    "/{memory_id}/transition",
    response_model=MemoryResponse,
    summary="Change memory lifecycle status",
    description=(
        "Transition a memory between lifecycle states "
        "(pending -> active|rejected, active -> deprecated, deprecated -> active)."
    ),
)
async def transition_memory(
    repository_id: str,
    memory_id: UUID,
    payload: MemoryTransitionRequest,
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> MemoryResponse:
    """Change the lifecycle status of a memory."""
    memory = await service.transition_memory(repository_id, memory_id, payload)
    return MemoryResponse.model_validate(memory)


@router.post(
    "/{memory_id}/supersede",
    response_model=MemoryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Supersede an existing memory",
    description=(
        "Atomically mark an active memory as 'superseded' and create a new active replacement "
        "linked via supersedes_memory_id."
    ),
)
async def supersede_memory(
    repository_id: str,
    memory_id: UUID,
    payload: MemorySupersedeRequest,
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> MemoryResponse:
    """Supersede an active memory with a new active memory."""
    memory = await service.supersede_memory(repository_id, memory_id, payload)
    return MemoryResponse.model_validate(memory)
