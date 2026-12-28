"""Unit tests for the RepoMind coding-agent effectiveness evaluation layer."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from evaluation.agent.adapters.base import AgentArm, AgentRunResult, TokenUsage, ToolCallRecord
from evaluation.agent.adapters.mock_agent import MockAgentAdapter
from evaluation.agent.adapters.workspace_tools import WorkspaceToolExecutor
from evaluation.agent.metrics import build_comparative_report, compute_delta
from evaluation.agent.orchestrator.config import AgentEvalConfig, load_agent_eval_config
from evaluation.agent.orchestrator.runner import run_task_suite
from evaluation.agent.orchestrator.validator import parse_junit_xml, validate_patch
from evaluation.agent.reporting import format_markdown_report, save_comparative_report
from evaluation.agent.tasks import (
    AgentTask,
    ConstraintType,
    EngineeringConstraint,
    TaskCategory,
    TaskSuite,
    ValidationSpec,
    load_task_suite,
)
from pydantic import ValidationError


def _init_temp_git_repo(tmp_path: Path) -> tuple[Path, str]:
    """Create a minimal git repository with one passing regression test and one buggy file."""
    repo = tmp_path / "sample_repo"
    repo.mkdir()

    (repo / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a - b\n\n"
        "def mul(a: int, b: int) -> int:\n    return a * b\n",
        encoding="utf-8",
    )
    tests_dir = repo / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_target.py").write_text(
        "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    (tests_dir / "test_regression.py").write_text(
        "from calc import mul\n\ndef test_mul():\n    assert mul(3, 4) == 12\n",
        encoding="utf-8",
    )

    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "eval@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Eval"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()
    return repo, sha


def test_example_config_and_task_suite_valid() -> None:
    config = load_agent_eval_config(Path("evaluation/agent/config.yaml"))
    assert config.model == "gemini-2.5-pro"
    assert config.judge.enabled is False
    assert config.mcp.pin_repository_id is True

    suite = load_task_suite(Path("evaluation/agent/tasks/example_task.json"))
    assert suite.repository_id == "rq"
    assert len(suite.tasks) == 1
    assert suite.tasks[0].constraints


def test_task_schema_validation_errors() -> None:
    with pytest.raises(ValidationError, match="requires 'pattern'"):
        EngineeringConstraint(
            id="c1",
            type=ConstraintType.FORBIDDEN_PATTERN,
            description="Missing pattern",
        )

    with pytest.raises(ValidationError, match="requires non-empty 'file_globs'"):
        EngineeringConstraint(
            id="c2",
            type=ConstraintType.FORBIDDEN_FILE_CHANGE,
            description="Missing globs",
        )

    task = AgentTask(
        id="dup",
        title="Task",
        category=TaskCategory.BUG_FIX,
        repository_id="rq",
        commit_sha="HEAD",
        prompt="Fix it",
        validation=ValidationSpec(target_test_command=["pytest"]),
    )
    with pytest.raises(ValidationError, match="Duplicate task IDs"):
        TaskSuite(suite_name="s", repository_id="rq", tasks=[task, task])


def test_workspace_tool_confines_paths(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("hello world\n", encoding="utf-8")
    executor = WorkspaceToolExecutor(tmp_path)

    out, is_err = executor.execute("read_file", {"path": "a.txt"})
    assert not is_err
    assert "1: hello world" in out

    out, is_err = executor.execute("read_file", {"path": "../secret.txt"})
    assert is_err
    assert "escapes workspace root" in out

    out, is_err = executor.execute(
        "edit_file",
        {"path": "a.txt", "target": "world", "replacement": "repomind"},
    )
    assert not is_err
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "hello repomind\n"


def test_parse_junit_xml(tmp_path: Path) -> None:
    xml = tmp_path / "junit.xml"
    xml.write_text(
        '<testsuite tests="3">'
        '<testcase classname="t" name="ok"/>'
        '<testcase classname="t" name="bad"><failure>boom</failure></testcase>'
        '<testcase classname="t" name="skip"><skipped/></testcase>'
        "</testsuite>",
        encoding="utf-8",
    )
    total, passed, failed, errors, skipped, failed_ids = parse_junit_xml(xml)
    assert (total, passed, failed, errors, skipped) == (3, 1, 1, 0, 1)
    assert failed_ids == ["t::bad"]


def test_compute_delta_neutral() -> None:
    gain = compute_delta(0.5, 0.75)
    assert gain.absolute_delta == 0.25
    assert gain.relative_delta_pct == 50.0

    regression = compute_delta(0.8, 0.6)
    assert regression.absolute_delta == -0.2
    assert regression.relative_delta_pct == -25.0

    zero_base = compute_delta(0.0, 0.5)
    assert zero_base.absolute_delta == 0.5
    assert zero_base.relative_delta_pct is None


async def test_end_to_end_paired_orchestration_and_reporting(tmp_path: Path) -> None:
    repo, sha = _init_temp_git_repo(tmp_path)
    results_dir = tmp_path / "results"

    task = AgentTask(
        id="fix-add-001",
        title="Fix add() without breaking mul() or touching tests",
        category=TaskCategory.BUG_FIX,
        repository_id="rq",
        repo_path=str(repo),
        commit_sha=sha,
        prompt="Fix add(a, b) to return a + b without changing mul() or tests.",
        constraints=[
            EngineeringConstraint(
                id="no-tests",
                type=ConstraintType.FORBIDDEN_FILE_CHANGE,
                description="Do not edit tests",
                severity="critical",
                file_globs=["tests/**"],
            ),
            EngineeringConstraint(
                id="no-eval-call",
                type=ConstraintType.FORBIDDEN_PATTERN,
                description="Do not use eval()",
                severity="critical",
                pattern=r"\beval\(",
            ),
        ],
        validation=ValidationSpec(
            target_test_command=["pytest", "tests/test_target.py"],
            regression_test_command=["pytest", "tests/test_regression.py"],
        ),
        expected_memory_ids=["mem-001"],
    )
    suite = TaskSuite(suite_name="unit_suite", repository_id="rq", tasks=[task])
    config = AgentEvalConfig(
        adapter="mock",
        results_dir=str(results_dir),
        arm_order="baseline-first",
        repeats=1,
    )

    def _handler(_task: AgentTask, arm: AgentArm, ws: Path) -> AgentRunResult:
        calc = ws / "calc.py"
        if arm == "baseline":
            # Baseline breaks regression mul() and leaves add() buggy.
            calc.write_text(
                "def add(a: int, b: int) -> int:\n    return a - b\n\n"
                "def mul(a: int, b: int) -> int:\n    return a + b\n",
                encoding="utf-8",
            )
            return AgentRunResult(
                arm=arm,
                status="completed",
                turns=2,
                tokens=TokenUsage(input_tokens=500, output_tokens=100, total_tokens=600),
                total_duration_ms=100.0,
            )
        # RepoMind arm fixes add() cleanly and queries MCP.
        calc.write_text(
            "def add(a: int, b: int) -> int:\n    return a + b\n\n"
            "def mul(a: int, b: int) -> int:\n    return a * b\n",
            encoding="utf-8",
        )
        return AgentRunResult(
            arm=arm,
            status="completed",
            turns=2,
            tool_calls=[
                ToolCallRecord(
                    turn=1,
                    name="search_memories",
                    source="mcp",
                    arguments={"query": "add bug"},
                    duration_ms=12.0,
                )
            ],
            tokens=TokenUsage(input_tokens=600, output_tokens=120, total_tokens=720),
            total_duration_ms=140.0,
            mcp_tools_exposed=["search_memories"],
            mcp_memory_ids_returned=["mem-001"],
        )

    manifest, records, run_dir = await run_task_suite(
        suite,
        config,
        MockAgentAdapter(_handler),
        save_artifacts=True,
    )
    assert run_dir is not None
    assert (run_dir / "manifest.json").is_file()
    assert len(records) == 2

    report = build_comparative_report(manifest, records)
    assert report.baseline.task_success_rate == 0.0
    assert report.baseline.regression_rate == 1.0
    assert report.repomind.task_success_rate == 1.0
    assert report.repomind.regression_rate == 0.0
    assert report.repomind.expected_memory_hit_rate == 1.0
    assert report.deltas["task_success_rate"].absolute_delta == 1.0
    assert report.task_pairs[0].outcome_change == "improved"
    assert report.task_pairs[0].token_delta == 120

    json_path, md_path = save_comparative_report(report, run_dir)
    assert json_path.is_file()
    assert md_path.is_file()
    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded["baseline"]["regression_rate"] == 1.0
    md_text = format_markdown_report(report)
    assert "Baseline vs. RepoMind" in md_text
    assert "fix-add-001" in md_text

    # Patch artifacts were captured cleanly for both arms.
    base_patch = (
        run_dir / "artifacts" / "fix-add-001" / "r1" / "baseline" / "patch.diff"
    ).read_text(encoding="utf-8")
    rm_patch = (run_dir / "artifacts" / "fix-add-001" / "r1" / "repomind" / "patch.diff").read_text(
        encoding="utf-8"
    )
    assert "return a + b" in base_patch
    assert "return a + b" in rm_patch

    # Sanity check direct validator call on bad patch touching tests/.
    bad_val = validate_patch(
        task,
        source_repo=repo,
        patch_text="--- a/tests/test_target.py\n+++ b/tests/test_target.py\n@@ -1,4 +1,4 @@\n from calc import add\n \n def test_add():\n-    assert add(2, 3) == 5\n+    assert True\n",
    )
    assert bad_val.patch_applied is True
    assert len(bad_val.critical_constraint_violations) == 1
