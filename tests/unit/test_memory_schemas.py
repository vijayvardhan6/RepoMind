"""Unit tests for memory Pydantic schemas and domain input validators."""

import pytest
from pydantic import ValidationError

from repomind.schemas.enums import MemoryScope, MemoryStatus, MemoryType, SourceRefType
from repomind.schemas.memory import (
    MemoryCreate,
    MemorySupersedeRequest,
    MemoryUpdate,
    SourceReferenceCreate,
    validate_repository_id,
)


def _valid_source_ref() -> dict[str, str]:
    return {
        "ref_type": SourceRefType.PULL_REQUEST,
        "external_id": "PR-101",
    }


def test_validate_repository_id_accepts_valid_formats() -> None:
    assert validate_repository_id("payments-service") == "payments-service"
    assert validate_repository_id("  acme/payments  ") == "acme/payments"
    assert validate_repository_id("org.team/repo_1") == "org.team/repo_1"


@pytest.mark.parametrize(
    "bad_repo",
    ["", "   ", "acme//payments", "/acme/payments", "acme/payments/", "../secret", "acme/.."],
)
def test_validate_repository_id_rejects_invalid_formats(bad_repo: str) -> None:
    with pytest.raises(ValueError):
        validate_repository_id(bad_repo)


def test_source_reference_requires_at_least_one_locator() -> None:
    with pytest.raises(ValidationError, match="at least one"):
        SourceReferenceCreate(ref_type=SourceRefType.DOCUMENT, url="   ", description="")

    ref = SourceReferenceCreate(
        ref_type=SourceRefType.COMMIT,
        commit_sha="  abc123  ",
    )
    assert ref.commit_sha == "abc123"


def test_memory_create_normalizes_scope_paths_and_tags() -> None:
    payload = MemoryCreate(
        title="  Retry policy  ",
        content="  Reuse idempotency keys.  ",
        memory_type=MemoryType.CONSTRAINT,
        scope=MemoryScope.REPOSITORY,
        status=MemoryStatus.ACTIVE,
        scope_paths=["src\\payments\\retry\\**", "src/payments/retry/**"],
        tags=["payments", "retry", "payments"],
        source_references=[SourceReferenceCreate(**_valid_source_ref())],
        created_by="alice@acme.dev",
    )
    assert payload.title == "Retry policy"
    assert payload.content == "Reuse idempotency keys."
    assert payload.scope_paths == ["src/payments/retry/**"]
    assert payload.tags == ["payments", "retry"]


def test_memory_create_rejects_invalid_fields() -> None:
    with pytest.raises(ValidationError):
        MemoryCreate(
            title="Test",
            content="Body",
            memory_type=MemoryType.DECISION,
            status=MemoryStatus.DEPRECATED,
            created_by="alice@acme.dev",
        )

    with pytest.raises(ValidationError):
        MemoryCreate(
            title="Test",
            content="Body",
            memory_type=MemoryType.DECISION,
            confidence=1.2,
            created_by="alice@acme.dev",
        )

    with pytest.raises(ValidationError):
        MemoryCreate(
            title="Test",
            content="Body",
            memory_type=MemoryType.DECISION,
            scope_paths=["../etc/passwd"],
            created_by="alice@acme.dev",
        )

    with pytest.raises(ValidationError):
        MemoryCreate(
            title="Test",
            content="Body",
            memory_type=MemoryType.DECISION,
            service_name="   ",
            created_by="alice@acme.dev",
        )


def test_memory_update_allows_partial_fields_and_rejects_blank_tags() -> None:
    update = MemoryUpdate(title="Updated title", updated_by="bob@acme.dev")
    assert update.source_references is None
    assert update.title == "Updated title"

    with pytest.raises(ValidationError):
        MemoryUpdate(tags=[""], updated_by="bob@acme.dev")


def test_memory_supersede_requires_source_references() -> None:
    with pytest.raises(ValidationError):
        MemorySupersedeRequest(
            title="New decision",
            content="Use async workers.",
            source_references=[],
            created_by="alice@acme.dev",
        )
