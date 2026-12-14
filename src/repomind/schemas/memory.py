"""Pydantic schemas and domain-level input validators for memory management."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from repomind.schemas.common import BaseSchema
from repomind.schemas.enums import (
    FeedbackType,
    MemoryScope,
    MemoryStatus,
    MemoryType,
    SourceRefType,
)

_REPOSITORY_ID_RE = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")


def validate_repository_id(value: str) -> str:
    """Validate and normalize a repository identifier."""
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("repository_id must not be empty.")
    if len(cleaned) > 255:
        raise ValueError("repository_id must be at most 255 characters.")
    if ".." in cleaned.split("/"):
        raise ValueError("repository_id must not contain '..' path segments.")
    if not _REPOSITORY_ID_RE.match(cleaned):
        raise ValueError(
            "repository_id may only contain alphanumeric characters, "
            "'.', '_', '-', and '/' separators."
        )
    return cleaned


def _dedupe_preserving_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in values:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _normalize_scope_paths(paths: list[str]) -> list[str]:
    normalized: list[str] = []
    for raw in paths:
        cleaned = raw.strip().replace("\\", "/")
        if not cleaned:
            raise ValueError("scope_paths entries must not be empty.")
        if "\x00" in cleaned:
            raise ValueError("scope_paths entries must not contain null bytes.")
        if ".." in cleaned.split("/"):
            raise ValueError("scope_paths entries must not contain '..' traversal segments.")
        normalized.append(cleaned)
    return _dedupe_preserving_order(normalized)


def _normalize_tags(tags: list[str]) -> list[str]:
    normalized: list[str] = []
    for raw in tags:
        cleaned = raw.strip()
        if not cleaned:
            raise ValueError("tags entries must not be empty.")
        normalized.append(cleaned)
    return _dedupe_preserving_order(normalized)


def _reject_blank_optional(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be blank when provided.")
    return cleaned


class SourceReferenceCreate(BaseSchema):
    """Provenance reference attached to a memory."""

    ref_type: SourceRefType
    url: str | None = Field(default=None, max_length=2048)
    commit_sha: str | None = Field(default=None, max_length=64)
    external_id: str | None = Field(default=None, max_length=255)
    description: str | None = None

    @field_validator("url", "commit_sha", "external_id", "description", mode="before")
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _require_locator(self) -> SourceReferenceCreate:
        if not any((self.url, self.commit_sha, self.external_id, self.description)):
            raise ValueError(
                "Source reference must provide at least one of: "
                "url, commit_sha, external_id, or description."
            )
        return self


class SourceReferenceResponse(BaseSchema):
    """Serialized provenance reference returned by the API."""

    id: UUID
    memory_id: UUID
    ref_type: SourceRefType
    url: str | None = None
    commit_sha: str | None = None
    external_id: str | None = None
    description: str | None = None
    created_at: datetime
    updated_at: datetime


class MemoryCreate(BaseSchema):
    """Request payload for creating a canonical memory."""

    repository_id: str | None = Field(default=None, max_length=255)
    title: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=1)
    memory_type: MemoryType
    scope: MemoryScope = MemoryScope.REPOSITORY
    status: MemoryStatus = MemoryStatus.PENDING
    service_name: str | None = Field(default=None, max_length=128)
    module_name: str | None = Field(default=None, max_length=128)
    scope_paths: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    extra_metadata: dict[str, Any] = Field(default_factory=dict)
    source_references: list[SourceReferenceCreate] = Field(default_factory=list)
    created_by: str = Field(min_length=1, max_length=255)

    @field_validator("repository_id")
    @classmethod
    def _validate_repository_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_repository_id(value)

    @field_validator("service_name")
    @classmethod
    def _validate_service_name(cls, value: str | None) -> str | None:
        return _reject_blank_optional(value, "service_name")

    @field_validator("module_name")
    @classmethod
    def _validate_module_name(cls, value: str | None) -> str | None:
        return _reject_blank_optional(value, "module_name")

    @field_validator("scope_paths")
    @classmethod
    def _validate_scope_paths(cls, value: list[str]) -> list[str]:
        return _normalize_scope_paths(value)

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, value: list[str]) -> list[str]:
        return _normalize_tags(value)

    @field_validator("status")
    @classmethod
    def _validate_initial_status(cls, value: MemoryStatus) -> MemoryStatus:
        if value not in {MemoryStatus.PENDING, MemoryStatus.ACTIVE}:
            raise ValueError("New memories may only be created with status 'pending' or 'active'.")
        return value


class MemoryUpdate(BaseSchema):
    """Request payload for partial updates to an existing memory."""

    title: str | None = Field(default=None, min_length=1, max_length=300)
    content: str | None = Field(default=None, min_length=1)
    memory_type: MemoryType | None = None
    scope: MemoryScope | None = None
    service_name: str | None = Field(default=None, max_length=128)
    module_name: str | None = Field(default=None, max_length=128)
    scope_paths: list[str] | None = None
    tags: list[str] | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    extra_metadata: dict[str, Any] | None = None
    source_references: list[SourceReferenceCreate] | None = None
    updated_by: str = Field(min_length=1, max_length=255)

    @field_validator("service_name")
    @classmethod
    def _validate_service_name(cls, value: str | None) -> str | None:
        return _reject_blank_optional(value, "service_name")

    @field_validator("module_name")
    @classmethod
    def _validate_module_name(cls, value: str | None) -> str | None:
        return _reject_blank_optional(value, "module_name")

    @field_validator("scope_paths")
    @classmethod
    def _validate_scope_paths(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _normalize_scope_paths(value)

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _normalize_tags(value)


class MemoryTransitionRequest(BaseSchema):
    """Request payload for changing a memory's lifecycle status."""

    target_status: MemoryStatus
    updated_by: str = Field(min_length=1, max_length=255)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _validate_reason(cls, value: str | None) -> str | None:
        return _reject_blank_optional(value, "reason")


class MemorySupersedeRequest(BaseSchema):
    """Request payload for atomically superseding an active memory."""

    title: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=1)
    memory_type: MemoryType | None = None
    scope: MemoryScope | None = None
    service_name: str | None = Field(default=None, max_length=128)
    module_name: str | None = Field(default=None, max_length=128)
    scope_paths: list[str] | None = None
    tags: list[str] | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    extra_metadata: dict[str, Any] = Field(default_factory=dict)
    source_references: list[SourceReferenceCreate] = Field(min_length=1)
    created_by: str = Field(min_length=1, max_length=255)

    @field_validator("service_name")
    @classmethod
    def _validate_service_name(cls, value: str | None) -> str | None:
        return _reject_blank_optional(value, "service_name")

    @field_validator("module_name")
    @classmethod
    def _validate_module_name(cls, value: str | None) -> str | None:
        return _reject_blank_optional(value, "module_name")

    @field_validator("scope_paths")
    @classmethod
    def _validate_scope_paths(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _normalize_scope_paths(value)

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _normalize_tags(value)


class MemoryListFilters(BaseSchema):
    """Filter criteria for listing repository memories."""

    statuses: list[MemoryStatus] | None = None
    memory_types: list[MemoryType] | None = None
    scope: MemoryScope | None = None
    service_name: str | None = None
    module_name: str | None = None
    tags: list[str] | None = None
    scope_paths: list[str] | None = None
    created_by: str | None = None
    min_confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class MemoryResponse(BaseSchema):
    """Canonical memory representation returned by API endpoints."""

    id: UUID
    repository_id: str
    service_name: str | None = None
    module_name: str | None = None
    title: str
    content: str
    memory_type: MemoryType
    scope: MemoryScope
    status: MemoryStatus
    confidence: float
    tags: list[str] = Field(default_factory=list)
    scope_paths: list[str] = Field(default_factory=list)
    extra_metadata: dict[str, Any] = Field(default_factory=dict)
    supersedes_memory_id: UUID | None = None
    created_by: str
    updated_by: str | None = None
    created_at: datetime
    updated_at: datetime
    source_references: list[SourceReferenceResponse] = Field(default_factory=list)


class MemoryFeedbackCreate(BaseSchema):
    """Request payload for reporting quality feedback on a memory."""

    feedback_type: FeedbackType
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("description")
    @classmethod
    def _validate_description(cls, value: str | None) -> str | None:
        return _reject_blank_optional(value, "description")


class MemoryFeedbackResponse(BaseSchema):
    """Serialized memory quality feedback record."""

    id: UUID
    memory_id: UUID
    repository_id: str
    feedback_type: FeedbackType
    description: str | None = None
    created_at: datetime
