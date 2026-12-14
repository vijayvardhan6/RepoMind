"""Unit tests for memory lifecycle state-machine and provenance rules."""

import pytest

from repomind.core.exceptions import InvalidLifecycleTransitionError, ProvenanceRequiredError
from repomind.schemas.enums import MemoryStatus
from repomind.services.lifecycle import (
    resolve_archive_target,
    validate_mutable_status,
    validate_provenance_for_status,
    validate_transition,
)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (MemoryStatus.PENDING, MemoryStatus.ACTIVE),
        (MemoryStatus.PENDING, MemoryStatus.REJECTED),
        (MemoryStatus.ACTIVE, MemoryStatus.DEPRECATED),
        (MemoryStatus.ACTIVE, MemoryStatus.SUPERSEDED),
        (MemoryStatus.DEPRECATED, MemoryStatus.ACTIVE),
    ],
)
def test_allowed_lifecycle_transitions(current: MemoryStatus, target: MemoryStatus) -> None:
    validate_transition(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (MemoryStatus.PENDING, MemoryStatus.PENDING),
        (MemoryStatus.PENDING, MemoryStatus.DEPRECATED),
        (MemoryStatus.PENDING, MemoryStatus.SUPERSEDED),
        (MemoryStatus.ACTIVE, MemoryStatus.ACTIVE),
        (MemoryStatus.ACTIVE, MemoryStatus.PENDING),
        (MemoryStatus.ACTIVE, MemoryStatus.REJECTED),
        (MemoryStatus.DEPRECATED, MemoryStatus.DEPRECATED),
        (MemoryStatus.DEPRECATED, MemoryStatus.REJECTED),
        (MemoryStatus.DEPRECATED, MemoryStatus.SUPERSEDED),
        (MemoryStatus.SUPERSEDED, MemoryStatus.ACTIVE),
        (MemoryStatus.SUPERSEDED, MemoryStatus.DEPRECATED),
        (MemoryStatus.REJECTED, MemoryStatus.ACTIVE),
        (MemoryStatus.REJECTED, MemoryStatus.PENDING),
    ],
)
def test_invalid_lifecycle_transitions_raise_conflict(
    current: MemoryStatus, target: MemoryStatus
) -> None:
    with pytest.raises(InvalidLifecycleTransitionError):
        validate_transition(current, target)


def test_validate_mutable_status() -> None:
    validate_mutable_status(MemoryStatus.PENDING)
    validate_mutable_status(MemoryStatus.ACTIVE)

    for status in (MemoryStatus.DEPRECATED, MemoryStatus.SUPERSEDED, MemoryStatus.REJECTED):
        with pytest.raises(InvalidLifecycleTransitionError):
            validate_mutable_status(status)


def test_validate_provenance_for_status() -> None:
    validate_provenance_for_status(MemoryStatus.PENDING, 0)
    validate_provenance_for_status(MemoryStatus.ACTIVE, 1)

    with pytest.raises(ProvenanceRequiredError):
        validate_provenance_for_status(MemoryStatus.ACTIVE, 0)


def test_resolve_archive_target() -> None:
    assert resolve_archive_target(MemoryStatus.ACTIVE) == MemoryStatus.DEPRECATED
    assert resolve_archive_target(MemoryStatus.PENDING) == MemoryStatus.REJECTED

    for status in (MemoryStatus.DEPRECATED, MemoryStatus.SUPERSEDED, MemoryStatus.REJECTED):
        with pytest.raises(InvalidLifecycleTransitionError):
            resolve_archive_target(status)
