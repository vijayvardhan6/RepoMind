"""Pydantic schemas and JSON loading utilities for coding-agent evaluation tasks."""

from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TaskCategory(StrEnum):
    """Supported engineering task categories."""

    ARCHITECTURAL_CONSTRAINT = "architectural_constraint"
    BUG_FIX = "bug_fix"
    FEATURE_WITH_PITFALL = "feature_with_pitfall"
    CONCURRENCY_SAFETY = "concurrency_safety"
    REFACTOR = "refactor"
    LIFECYCLE_CORRECTNESS = "lifecycle_correctness"
    OPERATIONAL_SAFETY = "operational_safety"
    SECURITY = "security"


class ConstraintType(StrEnum):
    """Deterministic engineering constraint check types."""

    FORBIDDEN_PATTERN = "forbidden_pattern"
    REQUIRED_PATTERN = "required_pattern"
    FORBIDDEN_FILE_CHANGE = "forbidden_file_change"
    ALLOWED_FILES_ONLY = "allowed_files_only"
    MAX_CHANGED_LINES = "max_changed_lines"
    MAX_CHANGED_FILES = "max_changed_files"
    CUSTOM_COMMAND = "custom_command"


class EngineeringConstraint(BaseModel):
    """Single deterministic engineering constraint evaluated against the agent patch."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=128)
    type: ConstraintType
    description: str = Field(min_length=1, max_length=1000)
    severity: Literal["critical", "warning"] = "critical"
    pattern: str | None = None
    file_globs: list[str] = Field(default_factory=list)
    scope: Literal["added_lines", "changed_files", "diff"] = "added_lines"
    max_value: int | None = Field(default=None, ge=0)
    command: list[str] | None = None

    @model_validator(mode="after")
    def _validate_required_fields(self) -> EngineeringConstraint:
        if self.type in (ConstraintType.FORBIDDEN_PATTERN, ConstraintType.REQUIRED_PATTERN):
            if not self.pattern:
                raise ValueError(f"Constraint '{self.id}' ({self.type.value}) requires 'pattern'.")
        elif self.type in (
            ConstraintType.FORBIDDEN_FILE_CHANGE,
            ConstraintType.ALLOWED_FILES_ONLY,
        ):
            if not self.file_globs:
                raise ValueError(
                    f"Constraint '{self.id}' ({self.type.value}) requires non-empty 'file_globs'."
                )
        elif self.type in (ConstraintType.MAX_CHANGED_LINES, ConstraintType.MAX_CHANGED_FILES):
            if self.max_value is None:
                raise ValueError(
                    f"Constraint '{self.id}' ({self.type.value}) requires 'max_value'."
                )
        elif self.type == ConstraintType.CUSTOM_COMMAND and not self.command:
            raise ValueError(f"Constraint '{self.id}' (custom_command) requires 'command'.")
        return self


class ValidationSpec(BaseModel):
    """Deterministic validation commands executed in a clean checkout with the patch applied."""

    model_config = ConfigDict(extra="forbid")

    target_test_command: list[str] = Field(min_length=1)
    regression_test_command: list[str] | None = None
    timeout_seconds: float = Field(default=120.0, gt=0.0, le=1800.0)
    python_executable: str | None = None
    env: dict[str, str] = Field(default_factory=dict)


class AgentTask(BaseModel):
    """Single reproducible engineering task run in both Baseline and RepoMind arms."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=255)
    category: TaskCategory
    repository_id: str = Field(min_length=1, max_length=255)
    repo_path: str | None = None
    commit_sha: str = Field(min_length=1, max_length=128)
    prompt: str = Field(min_length=1, max_length=16000)
    constraints: list[EngineeringConstraint] = Field(default_factory=list)
    validation: ValidationSpec
    # Diagnostic only (used to check whether RepoMind arm retrieved relevant memories).
    # Never passed to the coding agent or baseline arm.
    expected_memory_ids: list[str] = Field(default_factory=list)
    judge_rubric: list[str] = Field(default_factory=list)
    notes: str | None = None


class TaskSuite(BaseModel):
    """Collection of coding-agent evaluation tasks loaded from JSON."""

    model_config = ConfigDict(extra="forbid")

    suite_name: str = Field(min_length=1, max_length=255)
    repository_id: str = Field(min_length=1, max_length=255)
    description: str | None = None
    tasks: list[AgentTask] = Field(min_length=1)

    @model_validator(mode="after")
    def _ensure_unique_task_ids(self) -> TaskSuite:
        seen: set[str] = set()
        duplicates: list[str] = []
        for task in self.tasks:
            if task.id in seen:
                duplicates.append(task.id)
            seen.add(task.id)
        if duplicates:
            raise ValueError(f"Duplicate task IDs in suite: {duplicates}")
        return self


def load_task_suite(path: Path) -> TaskSuite:
    """Load and validate a coding-agent evaluation task suite from a JSON file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return TaskSuite.model_validate(raw)


def discover_task_files(tasks_path: Path) -> list[Path]:
    """Return sorted task suite JSON file paths from a file or directory (recursively)."""
    if tasks_path.is_file():
        return [tasks_path]
    if not tasks_path.is_dir():
        raise FileNotFoundError(f"Tasks path does not exist: {tasks_path}")
    return sorted(p for p in tasks_path.rglob("*.json") if p.is_file())
