"""FastAPI v1 endpoint for semantic memory retrieval."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from repomind.api.deps import get_search_service
from repomind.schemas.common import ErrorResponse
from repomind.schemas.search import SemanticSearchRequest, SemanticSearchResponse
from repomind.services.search_service import SemanticSearchService

router = APIRouter(
    prefix="/memories",
    tags=["search"],
    responses={
        422: {"model": ErrorResponse, "description": "Invalid search request"},
        502: {"model": ErrorResponse, "description": "Embedding provider error"},
    },
)


@router.post(
    "/search",
    response_model=SemanticSearchResponse,
    summary="Semantic memory retrieval",
    description=(
        "Generate a RETRIEVAL_QUERY embedding for the query and retrieve top-K matching "
        "memories using pgvector cosine similarity with SQL-level metadata filters."
    ),
)
async def search_memories(
    payload: SemanticSearchRequest,
    service: Annotated[SemanticSearchService, Depends(get_search_service)],
) -> SemanticSearchResponse:
    """Search repository memories by semantic similarity."""
    return await service.search(payload)
