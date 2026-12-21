"""Pydantic schemas for semantic memory search requests and responses."""

from __future__ import annotations

from typing import Any

from pydantic import Field, field_validator

from repomind.schemas.common import BaseSchema
from repomind.schemas.enums import MemoryScope, MemoryStatus, MemoryType
from repomind.schemas.memory import MemoryResponse, validate_repository_id


def _coerce_enum_list(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (str, MemoryType, MemoryStatus)):
        return [value]
    return value


class SemanticSearchRequest(BaseSchema):
    """Request payload for semantic similarity retrieval over repository memories."""

    query: str = Field(min_length=1, max_length=4000)
    repository_id: str = Field(min_length=1, max_length=255)
    service_name: str | None = Field(default=None, max_length=128)
    module_name: str | None = Field(default=None, max_length=128)
    memory_type: list[MemoryType] | None = None
    scope: MemoryScope | None = None
    status: list[MemoryStatus] | None = None
    tags: list[str] | None = None
    top_k: int = Field(default=10, ge=1, le=100)
    min_similarity: float = Field(default=0.0, ge=0.0, le=1.0)

    @field_validator("repository_id")
    @classmethod
    def _validate_repository_id(cls, value: str) -> str:
        return validate_repository_id(value)

    @field_validator("memory_type", "status", mode="before")
    @classmethod
    def _normalize_list_filters(cls, value: Any) -> Any:
        return _coerce_enum_list(value)

    @field_validator("service_name", "module_name")
    @classmethod
    def _reject_blank_optional(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Filter value must not be blank when provided.")
        return value

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [tag.strip() for tag in value if tag.strip()]
        if len(cleaned) != len(value):
            raise ValueError("tags entries must not be empty.")
        return cleaned


class SemanticSearchResultItem(BaseSchema):
    """Single semantic search hit with similarity score and canonical memory."""

    memory: MemoryResponse
    similarity: float = Field(ge=0.0, le=1.0)
    match_reasons: list[str] = Field(default_factory=list)


class SemanticSearchResponse(BaseSchema):
    """Response envelope for POST /api/v1/memories/search."""

    query: str
    repository_id: str
    total: int = Field(ge=0)
    results: list[SemanticSearchResultItem] = Field(default_factory=list)
    related_memories: list[SemanticSearchResultItem] = Field(default_factory=list)
