"""Paired A/B execution orchestrator for Baseline vs. RepoMind coding-agent evaluation."""

from __future__ import annotations

import json
import platform
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from evaluation.agent.adapters.base import AgentAdapter, AgentArm, AgentRunResult, TokenUsage
from evaluation.agent.orchestrator.config import AgentEvalConfig
from evaluation.agent.orchestrator.judge import SubjectiveEvaluation, evaluate_subjective_rubric
from evaluation.agent.orchestrator.validator import ValidationResult, validate_patch
from evaluation.agent.orchestrator.workspace import create_isolated_workspace, resolve_commit_sha
from evaluation.agent.tasks.schema import AgentTask, TaskSuite

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_name(value: str) -> str:
    return _SAFE_NAME_RE.sub("_", value).strip("_") or "run"


def _git_version() -> str:
    try:
        proc = subprocess.run(["git", "--version"], capture_output=True, text=True, check=False)
        return proc.stdout.strip() or "unknown"
    except OSError:
        return "unknown"


class ArmEvaluationRecord(BaseModel):
    """Complete captured record for a single (task, repeat, arm) execution."""

    task_id: str
    task_title: str
    category: str
    repository_id: str
    commit_sha: str
    repeat_index: int
    arm: AgentArm
    status: str
    error: str | None = None
    turns: int = 0
    tokens: TokenUsage = Field(default_factory=TokenUsage)
    estimated_cost_usd: float | None = None
    total_duration_ms: float = 0.0
    llm_duration_ms: float = 0.0
    tool_duration_ms: float = 0.0
    workspace_call_count: int = 0
    mcp_call_count: int = 0
    mcp_tools_exposed: list[str] = Field(default_factory=list)
    mcp_memory_ids_returned: list[str] = Field(default_factory=list)
    expected_memory_ids: list[str] = Field(default_factory=list)
    expected_memory_ids_hit: list[str] = Field(default_factory=list)
    validation: ValidationResult
    task_succeeded: bool = False
    test_pass_rate: float | None = None
    has_constraint_violation: bool = False
    has_critical_constraint_violation: bool = False
    has_regression: bool = False
    failure_reasons: list[str] = Field(default_factory=list)
    artifact_dir: str | None = None
    # Strictly separated optional subjective score.
    subjective_evaluation: SubjectiveEvaluation | None = None


class RunManifest(BaseModel):
    """Immutable environment and configuration snapshot for reproducibility."""

    run_id: str
    timestamp: str
    suite_name: str
    suite_file: str | None = None
    repository_id: str
    adapter: str
    model: str
    model_version: str
    temperature: float
    seed: int | None = None
    config_hash: str
    arm_order: str
    repeats: int
    budget: dict[str, Any]
    mcp_pin_repository_id: bool
    python_version: str
    git_version: str


def _classify_outcome(
    run_result: AgentRunResult,
    validation: ValidationResult,
) -> tuple[bool, float | None, bool, bool, bool, list[str]]:
    reasons: list[str] = []

    if run_result.status == "budget_exceeded":
        reasons.append("budget_exceeded")
    elif run_result.status == "timeout":
        reasons.append("timeout")
    elif run_result.status == "error":
        reasons.append("agent_error")

    if not validation.patch_applied:
        reasons.append("patch_apply_error")

    target = validation.target_tests
    test_pass_rate: float | None = None
    if target is not None:
        if target.total > 0:
            test_pass_rate = round(target.passed / target.total, 4)
        else:
            test_pass_rate = 1.0 if target.succeeded else 0.0
        if not target.succeeded:
            reasons.append("test_failure")

    has_regression = validation.has_regression
    if has_regression:
        reasons.append("regression")

    has_any_violation = len(validation.all_constraint_violations) > 0
    has_critical_violation = len(validation.critical_constraint_violations) > 0
    if has_critical_violation:
        reasons.append("critical_constraint_violation")
    elif has_any_violation:
        reasons.append("warning_constraint_violation")

    task_succeeded = (
        validation.patch_applied
        and target is not None
        and target.succeeded
        and not has_regression
        and not has_critical_violation
        and run_result.status not in ("error", "timeout")
    )
    return (
        task_succeeded,
        test_pass_rate,
        has_any_violation,
        has_critical_violation,
        has_regression,
        reasons,
    )


def _arm_sequence(arm_order: str, task_idx: int, repeat_idx: int) -> list[AgentArm]:
    if arm_order == "baseline-first":
        return ["baseline", "repomind"]
    if arm_order == "repomind-first":
        return ["repomind", "baseline"]
    # Alternating removes execution-order bias across tasks/repeats.
    return (
        ["baseline", "repomind"] if (task_idx + repeat_idx) % 2 == 0 else ["repomind", "baseline"]
    )


def _save_arm_artifacts(
    artifact_dir: Path,
    *,
    patch_text: str,
    run_result: AgentRunResult,
    validation: ValidationResult,
) -> None:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "patch.diff").write_text(patch_text, encoding="utf-8")
    (artifact_dir / "transcript.json").write_text(
        json.dumps(run_result.model_dump(mode="json"), indent=2) + "\n",
        encoding="utf-8",
    )
    (artifact_dir / "validation.json").write_text(
        json.dumps(validation.model_dump(mode="json"), indent=2) + "\n",
        encoding="utf-8",
    )


async def run_task_suite(
    suite: TaskSuite,
    config: AgentEvalConfig,
    adapter: AgentAdapter,
    *,
    suite_file: str | None = None,
    save_artifacts: bool = True,
) -> tuple[RunManifest, list[ArmEvaluationRecord], Path | None]:
    """Execute every task in ``suite`` under both Baseline and RepoMind arms."""
    ts_iso = datetime.now(UTC).isoformat()
    ts_slug = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"agent_eval_{_safe_name(suite.suite_name)}_{ts_slug}"

    run_dir: Path | None = None
    if save_artifacts:
        run_dir = Path(config.results_dir) / run_id
        counter = 1
        while run_dir.exists():
            run_id = f"agent_eval_{_safe_name(suite.suite_name)}_{ts_slug}_{counter}"
            run_dir = Path(config.results_dir) / run_id
            counter += 1
        run_dir.mkdir(parents=True, exist_ok=True)

    manifest = RunManifest(
        run_id=run_id,
        timestamp=ts_iso,
        suite_name=suite.suite_name,
        suite_file=suite_file,
        repository_id=suite.repository_id,
        adapter=config.adapter,
        model=config.model,
        model_version=config.model_version,
        temperature=config.temperature,
        seed=config.seed,
        config_hash=config.config_hash(),
        arm_order=config.arm_order,
        repeats=config.repeats,
        budget=config.budget.model_dump(mode="json"),
        mcp_pin_repository_id=config.mcp.pin_repository_id,
        python_version=platform.python_version(),
        git_version=_git_version(),
    )

    if run_dir is not None:
        (run_dir / "manifest.json").write_text(
            json.dumps(manifest.model_dump(mode="json"), indent=2) + "\n",
            encoding="utf-8",
        )

    records: list[ArmEvaluationRecord] = []
    for task_idx, task in enumerate(suite.tasks):
        repo_path_str = task.repo_path or config.default_repo_path
        if not repo_path_str:
            raise ValueError(
                f"Task '{task.id}' has no repo_path and config.default_repo_path is unset."
            )
        repo_path = Path(repo_path_str)
        pinned_sha = resolve_commit_sha(repo_path, task.commit_sha)
        pinned_task = task.model_copy(update={"commit_sha": pinned_sha})

        for repeat_idx in range(1, config.repeats + 1):
            for arm in _arm_sequence(config.arm_order, task_idx, repeat_idx):
                record = await _run_single_arm(
                    task=pinned_task,
                    repo_path=repo_path,
                    arm=arm,
                    repeat_index=repeat_idx,
                    config=config,
                    adapter=adapter,
                    run_dir=run_dir,
                )
                records.append(record)

    return manifest, records, run_dir


async def _run_single_arm(
    *,
    task: AgentTask,
    repo_path: Path,
    arm: AgentArm,
    repeat_index: int,
    config: AgentEvalConfig,
    adapter: AgentAdapter,
    run_dir: Path | None,
) -> ArmEvaluationRecord:
    patch_text = ""
    changed_files: list[str] = []

    with create_isolated_workspace(
        repo_path,
        task.commit_sha,
        prefix=f"repomind_{arm}_",
    ) as agent_ws:
        try:
            run_result = await adapter.run_task(
                task=task,
                arm=arm,
                workspace_path=agent_ws.worktree_path,
                config=config,
            )
        except Exception as exc:
            run_result = AgentRunResult(
                arm=arm,
                status="error",
                error=f"{type(exc).__name__}: {exc}",
            )
        patch_text, changed_files, _, _ = agent_ws.capture_patch()

    validation = validate_patch(
        task,
        source_repo=repo_path,
        patch_text=patch_text,
        changed_files=changed_files,
    )

    subjective = await evaluate_subjective_rubric(
        task=task,
        patch_text=patch_text,
        final_message=run_result.final_message,
        judge_config=config.judge,
    )

    (
        task_succeeded,
        test_pass_rate,
        has_any_violation,
        has_critical_violation,
        has_regression,
        failure_reasons,
    ) = _classify_outcome(run_result, validation)

    expected_set = set(task.expected_memory_ids)
    hits = [mid for mid in run_result.mcp_memory_ids_returned if mid in expected_set]

    artifact_dir_str: str | None = None
    if run_dir is not None:
        artifact_dir = run_dir / "artifacts" / _safe_name(task.id) / f"r{repeat_index}" / arm
        _save_arm_artifacts(
            artifact_dir,
            patch_text=patch_text,
            run_result=run_result,
            validation=validation,
        )
        artifact_dir_str = str(artifact_dir)

    est_cost = config.estimate_cost_usd(
        input_tokens=run_result.tokens.input_tokens,
        output_tokens=run_result.tokens.output_tokens,
        cached_tokens=run_result.tokens.cached_tokens,
    )

    return ArmEvaluationRecord(
        task_id=task.id,
        task_title=task.title,
        category=task.category.value,
        repository_id=task.repository_id,
        commit_sha=task.commit_sha,
        repeat_index=repeat_index,
        arm=arm,
        status=run_result.status,
        error=run_result.error,
        turns=run_result.turns,
        tokens=run_result.tokens,
        estimated_cost_usd=est_cost,
        total_duration_ms=run_result.total_duration_ms,
        llm_duration_ms=run_result.llm_duration_ms,
        tool_duration_ms=run_result.tool_duration_ms,
        workspace_call_count=run_result.workspace_call_count,
        mcp_call_count=run_result.mcp_call_count,
        mcp_tools_exposed=run_result.mcp_tools_exposed,
        mcp_memory_ids_returned=run_result.mcp_memory_ids_returned,
        expected_memory_ids=task.expected_memory_ids,
        expected_memory_ids_hit=hits,
        validation=validation,
        task_succeeded=task_succeeded,
        test_pass_rate=test_pass_rate,
        has_constraint_violation=has_any_violation,
        has_critical_constraint_violation=has_critical_violation,
        has_regression=has_regression,
        failure_reasons=failure_reasons,
        artifact_dir=artifact_dir_str,
        subjective_evaluation=subjective,
    )
