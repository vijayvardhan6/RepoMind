"""Pure lifecycle state-machine and provenance validation rules for memories."""

from repomind.core.exceptions import InvalidLifecycleTransitionError, ProvenanceRequiredError
from repomind.schemas.enums import MemoryStatus

ALLOWED_TRANSITIONS: dict[MemoryStatus, frozenset[MemoryStatus]] = {
    MemoryStatus.PENDING: frozenset({MemoryStatus.ACTIVE, MemoryStatus.REJECTED}),
    MemoryStatus.ACTIVE: frozenset({MemoryStatus.DEPRECATED, MemoryStatus.SUPERSEDED}),
    MemoryStatus.DEPRECATED: frozenset({MemoryStatus.ACTIVE}),
    MemoryStatus.SUPERSEDED: frozenset(),
    MemoryStatus.REJECTED: frozenset(),
}

MUTABLE_STATUSES: frozenset[MemoryStatus] = frozenset(
    {MemoryStatus.PENDING, MemoryStatus.ACTIVE}
)


def validate_transition(current: MemoryStatus, target: MemoryStatus) -> None:
    """Validate that a lifecycle transition from current to target is permitted."""
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidLifecycleTransitionError(
            f"Cannot transition memory from '{current.value}' to '{target.value}'.",
            details={
                "current_status": current.value,
                "target_status": target.value,
                "allowed_targets": sorted(s.value for s in ALLOWED_TRANSITIONS[current]),
            },
        )


def validate_mutable_status(current: MemoryStatus) -> None:
    """Ensure a memory is in a lifecycle state that permits content/metadata edits."""
    if current not in MUTABLE_STATUSES:
        raise InvalidLifecycleTransitionError(
            f"Memory in '{current.value}' status cannot be modified.",
            details={"current_status": current.value},
        )


def validate_provenance_for_status(status: MemoryStatus, source_ref_count: int) -> None:
    """Enforce that active memories have at least one provenance source reference."""
    if status == MemoryStatus.ACTIVE and source_ref_count < 1:
        raise ProvenanceRequiredError(
            "Active memories must have at least one source reference.",
            details={"status": status.value, "source_reference_count": source_ref_count},
        )


def resolve_archive_target(current: MemoryStatus) -> MemoryStatus:
    """Determine the target archived lifecycle status for a DELETE/archive operation."""
    if current == MemoryStatus.ACTIVE:
        return MemoryStatus.DEPRECATED
    if current == MemoryStatus.PENDING:
        return MemoryStatus.REJECTED
    raise InvalidLifecycleTransitionError(
        f"Memory in '{current.value}' status is already archived or terminal.",
        details={"current_status": current.value},
    )
