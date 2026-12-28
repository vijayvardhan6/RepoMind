"""Deterministic patch validation: tests, regressions, and engineering constraints."""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from evaluation.agent.orchestrator.workspace import (
    create_isolated_workspace,
    extract_added_lines,
    parse_diff_line_counts,
)
from evaluation.agent.tasks.schema import (
    AgentTask,
    ConstraintType,
    EngineeringConstraint,
)


class TestSuiteOutcome(BaseModel):
    """Deterministic test execution result parsed from JUnit XML when available."""

    command: list[str]
    exit_code: int | None = None
    timed_out: bool = False
    duration_ms: float = 0.0
    total: int = 0
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    failed_test_ids: list[str] = Field(default_factory=list)
    stdout_tail: str = ""
    stderr_tail: str = ""
    succeeded: bool = False


class ConstraintCheckResult(BaseModel):
    """Result of checking a single deterministic engineering constraint."""

    id: str
    type: str
    severity: Literal["critical", "warning"]
    description: str
    passed: bool
    evidence: str | None = None


class ValidationResult(BaseModel):
    """Complete deterministic validation outcome for a single agent run."""

    patch_applied: bool = False
    patch_apply_error: str | None = None
    changed_files: list[str] = Field(default_factory=list)
    added_lines: int = 0
    deleted_lines: int = 0
    target_tests: TestSuiteOutcome | None = None
    regression_tests: TestSuiteOutcome | None = None
    constraints: list[ConstraintCheckResult] = Field(default_factory=list)
    validation_duration_ms: float = 0.0

    @property
    def critical_constraint_violations(self) -> list[ConstraintCheckResult]:
        return [c for c in self.constraints if not c.passed and c.severity == "critical"]

    @property
    def all_constraint_violations(self) -> list[ConstraintCheckResult]:
        return [c for c in self.constraints if not c.passed]

    @property
    def has_regression(self) -> bool:
        if self.regression_tests is None:
            return False
        return not self.regression_tests.succeeded


def _tail(text: str, max_chars: int = 2000) -> str:
    if len(text) <= max_chars:
        return text
    return "...\n" + text[-max_chars:]


def _is_pytest_command(cmd: list[str]) -> bool:
    if not cmd:
        return False
    first = Path(cmd[0]).name.lower()
    if first in ("pytest", "pytest.exe"):
        return True
    return len(cmd) >= 3 and cmd[1] == "-m" and cmd[2] == "pytest"


def _rewrite_command_python(cmd: list[str], python_exe: str) -> list[str]:
    if not cmd:
        return cmd
    first = Path(cmd[0]).name.lower()
    if first in ("pytest", "pytest.exe"):
        return [python_exe, "-m", "pytest", *cmd[1:]]
    if first in ("python", "python.exe", "python3", "python3.exe"):
        return [python_exe, *cmd[1:]]
    return list(cmd)


def parse_junit_xml(xml_path: Path) -> tuple[int, int, int, int, int, list[str]]:
    """Parse pytest JUnit XML into ``(total, passed, failed, errors, skipped, failed_ids)``."""
    tree = ET.parse(xml_path)
    root = tree.getroot()
    cases = list(root.iter("testcase"))
    total = len(cases)
    failed = 0
    errors = 0
    skipped = 0
    failed_ids: list[str] = []

    for tc in cases:
        classname = tc.attrib.get("classname", "")
        name = tc.attrib.get("name", "")
        test_id = f"{classname}::{name}" if classname else name
        if tc.find("failure") is not None:
            failed += 1
            failed_ids.append(test_id)
        elif tc.find("error") is not None:
            errors += 1
            failed_ids.append(test_id)
        elif tc.find("skipped") is not None:
            skipped += 1

    passed = max(total - failed - errors - skipped, 0)
    return total, passed, failed, errors, skipped, failed_ids


def _run_test_command(
    raw_command: list[str],
    *,
    cwd: Path,
    timeout_seconds: float,
    python_executable: str,
    extra_env: dict[str, str],
) -> TestSuiteOutcome:
    command = _rewrite_command_python(raw_command, python_executable)
    env = os.environ.copy()
    env.update(extra_env)

    junit_file: Path | None = None
    temp_dir: Path | None = None
    exec_cmd = list(command)
    if _is_pytest_command(exec_cmd) and not any(arg.startswith("--junitxml") for arg in exec_cmd):
        temp_dir = Path(tempfile.mkdtemp(prefix="repomind_junit_"))
        junit_file = temp_dir / "results.xml"
        exec_cmd.append(f"--junitxml={junit_file}")

    start = time.perf_counter()
    try:
        proc = subprocess.run(
            exec_cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        duration_ms = round((time.perf_counter() - start) * 1000.0, 3)
        outcome = TestSuiteOutcome(
            command=raw_command,
            exit_code=proc.returncode,
            timed_out=False,
            duration_ms=duration_ms,
            stdout_tail=_tail(proc.stdout),
            stderr_tail=_tail(proc.stderr),
            succeeded=(proc.returncode == 0),
        )
        if junit_file is not None and junit_file.is_file():
            try:
                total, passed, failed, errors, skipped, failed_ids = parse_junit_xml(junit_file)
                outcome.total = total
                outcome.passed = passed
                outcome.failed = failed
                outcome.errors = errors
                outcome.skipped = skipped
                outcome.failed_test_ids = failed_ids
            except ET.ParseError:
                pass
        return outcome
    except subprocess.TimeoutExpired as exc:
        duration_ms = round((time.perf_counter() - start) * 1000.0, 3)
        stdout = (
            exc.stdout.decode("utf-8", errors="replace")
            if isinstance(exc.stdout, bytes)
            else (exc.stdout or "")
        )
        stderr = (
            exc.stderr.decode("utf-8", errors="replace")
            if isinstance(exc.stderr, bytes)
            else (exc.stderr or "")
        )
        return TestSuiteOutcome(
            command=raw_command,
            exit_code=None,
            timed_out=True,
            duration_ms=duration_ms,
            stdout_tail=_tail(stdout),
            stderr_tail=_tail(stderr),
            succeeded=False,
        )
    finally:
        if temp_dir is not None and temp_dir.exists():
            import shutil

            shutil.rmtree(temp_dir, ignore_errors=True)


def _matches_any_glob(rel_path: str, globs: list[str]) -> bool:
    normalized = rel_path.replace("\\", "/")
    return any(fnmatch.fnmatch(normalized, pattern) for pattern in globs)


def evaluate_constraint(
    constraint: EngineeringConstraint,
    *,
    worktree_path: Path,
    patch_text: str,
    changed_files: list[str],
    added_lines_count: int,
    deleted_lines_count: int,
    python_executable: str,
    timeout_seconds: float,
    extra_env: dict[str, str],
) -> ConstraintCheckResult:
    """Evaluate one deterministic engineering constraint against the patched workspace."""
    ctype = constraint.type

    if ctype == ConstraintType.FORBIDDEN_FILE_CHANGE:
        violating = [f for f in changed_files if _matches_any_glob(f, constraint.file_globs)]
        return ConstraintCheckResult(
            id=constraint.id,
            type=ctype.value,
            severity=constraint.severity,
            description=constraint.description,
            passed=len(violating) == 0,
            evidence=f"Modified forbidden files: {violating}" if violating else None,
        )

    if ctype == ConstraintType.ALLOWED_FILES_ONLY:
        disallowed = [f for f in changed_files if not _matches_any_glob(f, constraint.file_globs)]
        return ConstraintCheckResult(
            id=constraint.id,
            type=ctype.value,
            severity=constraint.severity,
            description=constraint.description,
            passed=len(disallowed) == 0,
            evidence=f"Modified disallowed files: {disallowed}" if disallowed else None,
        )

    if ctype == ConstraintType.MAX_CHANGED_LINES:
        total_changed = added_lines_count + deleted_lines_count
        assert constraint.max_value is not None
        return ConstraintCheckResult(
            id=constraint.id,
            type=ctype.value,
            severity=constraint.severity,
            description=constraint.description,
            passed=total_changed <= constraint.max_value,
            evidence=(
                f"Changed {total_changed} lines > max {constraint.max_value}"
                if total_changed > constraint.max_value
                else None
            ),
        )

    if ctype == ConstraintType.MAX_CHANGED_FILES:
        assert constraint.max_value is not None
        return ConstraintCheckResult(
            id=constraint.id,
            type=ctype.value,
            severity=constraint.severity,
            description=constraint.description,
            passed=len(changed_files) <= constraint.max_value,
            evidence=(
                f"Changed {len(changed_files)} files > max {constraint.max_value}"
                if len(changed_files) > constraint.max_value
                else None
            ),
        )

    if ctype in (ConstraintType.FORBIDDEN_PATTERN, ConstraintType.REQUIRED_PATTERN):
        assert constraint.pattern is not None
        regex = re.compile(constraint.pattern, re.MULTILINE)
        scoped_files = (
            [f for f in changed_files if _matches_any_glob(f, constraint.file_globs)]
            if constraint.file_globs
            else changed_files
        )

        haystack_parts: list[str] = []
        if constraint.scope == "diff":
            haystack_parts.append(patch_text)
        elif constraint.scope == "added_lines":
            added_by_file = extract_added_lines(patch_text)
            for f in scoped_files:
                haystack_parts.extend(added_by_file.get(f, []))
        elif constraint.scope == "changed_files":
            for f in scoped_files:
                file_path = worktree_path / f
                if file_path.is_file():
                    haystack_parts.append(file_path.read_text(encoding="utf-8", errors="replace"))

        haystack = "\n".join(haystack_parts)
        matched = regex.search(haystack) is not None
        if ctype == ConstraintType.FORBIDDEN_PATTERN:
            passed = not matched
            evidence = f"Matched forbidden pattern {constraint.pattern!r}" if matched else None
        else:
            passed = matched
            evidence = (
                f"Required pattern {constraint.pattern!r} not found in scope={constraint.scope}"
                if not matched
                else None
            )
        return ConstraintCheckResult(
            id=constraint.id,
            type=ctype.value,
            severity=constraint.severity,
            description=constraint.description,
            passed=passed,
            evidence=evidence,
        )

    if ctype == ConstraintType.CUSTOM_COMMAND:
        assert constraint.command is not None
        cmd = _rewrite_command_python(constraint.command, python_executable)
        env = os.environ.copy()
        env.update(extra_env)
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(worktree_path),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            passed = proc.returncode == 0
            evidence = (
                None
                if passed
                else f"Command exited {proc.returncode}: {_tail(proc.stderr or proc.stdout, 500)}"
            )
        except subprocess.TimeoutExpired:
            passed = False
            evidence = f"Command timed out after {timeout_seconds}s"
        return ConstraintCheckResult(
            id=constraint.id,
            type=ctype.value,
            severity=constraint.severity,
            description=constraint.description,
            passed=passed,
            evidence=evidence,
        )

    raise ValueError(f"Unsupported constraint type: {ctype}")


def validate_patch(
    task: AgentTask,
    *,
    source_repo: Path,
    patch_text: str,
    changed_files: list[str] | None = None,
) -> ValidationResult:
    """Apply ``patch_text`` in a fresh clean worktree and run all deterministic checks."""
    start = time.perf_counter()
    added_lines, deleted_lines = parse_diff_line_counts(patch_text)
    python_exe = task.validation.python_executable or sys.executable

    with create_isolated_workspace(
        source_repo,
        task.commit_sha,
        prefix="repomind_val_",
    ) as val_ws:
        applied, apply_err = val_ws.apply_patch(patch_text)
        if not applied:
            return ValidationResult(
                patch_applied=False,
                patch_apply_error=apply_err,
                changed_files=changed_files or [],
                added_lines=added_lines,
                deleted_lines=deleted_lines,
                validation_duration_ms=round((time.perf_counter() - start) * 1000.0, 3),
            )

        effective_changed = changed_files
        if effective_changed is None:
            _, effective_changed, added_lines, deleted_lines = val_ws.capture_patch()

        target_outcome = _run_test_command(
            task.validation.target_test_command,
            cwd=val_ws.worktree_path,
            timeout_seconds=task.validation.timeout_seconds,
            python_executable=python_exe,
            extra_env=task.validation.env,
        )

        regression_outcome: TestSuiteOutcome | None = None
        if task.validation.regression_test_command:
            regression_outcome = _run_test_command(
                task.validation.regression_test_command,
                cwd=val_ws.worktree_path,
                timeout_seconds=task.validation.timeout_seconds,
                python_executable=python_exe,
                extra_env=task.validation.env,
            )

        constraint_results = [
            evaluate_constraint(
                constraint,
                worktree_path=val_ws.worktree_path,
                patch_text=patch_text,
                changed_files=effective_changed,
                added_lines_count=added_lines,
                deleted_lines_count=deleted_lines,
                python_executable=python_exe,
                timeout_seconds=task.validation.timeout_seconds,
                extra_env=task.validation.env,
            )
            for constraint in task.constraints
        ]

        return ValidationResult(
            patch_applied=True,
            changed_files=effective_changed,
            added_lines=added_lines,
            deleted_lines=deleted_lines,
            target_tests=target_outcome,
            regression_tests=regression_outcome,
            constraints=constraint_results,
            validation_duration_ms=round((time.perf_counter() - start) * 1000.0, 3),
        )
