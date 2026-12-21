"""Pydantic models and JSON loading utilities for evaluation datasets."""

from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from repomind.schemas.enums import MemoryScope, MemoryStatus, MemoryType


class QueryCategory(StrEnum):
    """Supported evaluation query categories."""

    DIRECT_RETRIEVAL = "direct_retrieval"
    SEMANTIC_RETRIEVAL = "semantic_retrieval"
    CONCEPTUAL_RETRIEVAL = "conceptual_retrieval"
    MULTI_MEMORY_RETRIEVAL = "multi_memory_retrieval"
    METADATA_FILTER = "metadata_filter"
    AMBIGUOUS_RETRIEVAL = "ambiguous_retrieval"
    HARD_NEGATIVE = "hard_negative"
    NEGATIVE_RETRIEVAL = "negative_retrieval"


class QueryFilters(BaseModel):
    """Optional search filters forwarded to POST /api/v1/memories/search."""

    model_config = ConfigDict(extra="forbid")

    service_name: str | None = Field(default=None, max_length=128)
    module_name: str | None = Field(default=None, max_length=128)
    memory_type: list[MemoryType] | None = None
    scope: MemoryScope | None = None
    status: list[MemoryStatus] | None = None
    tags: list[str] | None = None
    min_similarity: float | None = Field(default=None, ge=0.0, le=1.0)

    def to_request_payload(self) -> dict[str, object]:
        """Serialize non-null filters for the search API request body."""
        return self.model_dump(mode="json", exclude_none=True)


class EvaluationQuery(BaseModel):
    """Single golden evaluation query and its expected retrieval outcome."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=128)
    repository_id: str | None = Field(default=None, max_length=255)
    query: str = Field(min_length=1, max_length=4000)
    category: QueryCategory
    answerability: str | None = Field(default=None, max_length=64)
    expected_memory_ids: list[UUID] = Field(default_factory=list)
    relevance_grades: dict[str, float] | None = None
    filters: QueryFilters | None = None
    top_k: int | None = Field(default=None, ge=1, le=100)
    notes: str | None = None

    @property
    def is_negative(self) -> bool:
        """Return True when this query expects zero relevant memories."""
        return (
            self.category == QueryCategory.NEGATIVE_RETRIEVAL
            or len(self.expected_memory_ids) == 0
        )

    @model_validator(mode="after")
    def _validate_relevance_consistency(self) -> EvaluationQuery:
        if self.category == QueryCategory.NEGATIVE_RETRIEVAL and self.expected_memory_ids:
            raise ValueError(
                f"Query '{self.id}' is marked negative_retrieval but specifies expected_memory_ids."
            )
        if self.category == QueryCategory.NEGATIVE_RETRIEVAL and self.relevance_grades:
            raise ValueError(
                f"Query '{self.id}' is marked negative_retrieval but specifies relevance_grades."
            )
        if self.relevance_grades is not None:
            for mem_id_str, grade in self.relevance_grades.items():
                try:
                    UUID(mem_id_str)
                except ValueError as exc:
                    raise ValueError(
                        f"Query '{self.id}' has invalid UUID in relevance_grades: '{mem_id_str}'."
                    ) from exc
                if grade < 0:
                    raise ValueError(
                        f"Query '{self.id}' has negative relevance grade for '{mem_id_str}'."
                    )
        return self

    def resolved_relevance_grades(self) -> dict[str, float]:
        """Return a mapping of expected memory UUID strings to non-negative relevance grades.

        When explicit ``relevance_grades`` are provided, they are used directly.
        Otherwise every ID in ``expected_memory_ids`` receives binary relevance ``1.0``.
        """
        if self.relevance_grades is not None:
            return {str(UUID(k)): float(v) for k, v in self.relevance_grades.items()}
        return {str(mid): 1.0 for mid in self.expected_memory_ids}


class EvaluationDataset(BaseModel):
    """Repository-specific golden evaluation dataset loaded from JSON."""

    model_config = ConfigDict(extra="forbid")

    dataset_name: str = Field(min_length=1, max_length=255)
    repository_id: str = Field(min_length=1, max_length=255)
    description: str | None = None
    queries: list[EvaluationQuery] = Field(min_length=1)

    @model_validator(mode="after")
    def _ensure_unique_query_ids(self) -> EvaluationDataset:
        seen: set[str] = set()
        duplicates: list[str] = []
        for q in self.queries:
            if q.id in seen:
                duplicates.append(q.id)
            seen.add(q.id)
        if duplicates:
            raise ValueError(f"Duplicate query IDs in dataset: {duplicates}")
        return self


def load_dataset(path: Path) -> EvaluationDataset:
    """Load and validate an evaluation dataset from a JSON file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return EvaluationDataset.model_validate(raw)


def discover_dataset_files(dataset_path: Path) -> list[Path]:
    """Return sorted dataset JSON file paths from a file or directory (recursively)."""
    if dataset_path.is_file():
        return [dataset_path]
    if not dataset_path.is_dir():
        raise FileNotFoundError(f"Dataset path does not exist: {dataset_path}")
    return sorted(p for p in dataset_path.rglob("*.json") if p.is_file())
