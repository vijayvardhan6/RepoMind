"""JSON persistence, Markdown comparative report, and terminal summary formatting."""

from __future__ import annotations

import json
from pathlib import Path

from evaluation.agent.metrics.effectiveness import ComparativeReport, MetricDelta


def _fmt_pct(value: float | None) -> str:
    return "N/A" if value is None else f"{value * 100:.1f}%"


def _fmt_num(value: float | None, digits: int = 2) -> str:
    return "N/A" if value is None else f"{value:.{digits}f}"


def _fmt_usd(value: float | None) -> str:
    return "N/A" if value is None else f"${value:.4f}"


def _fmt_delta(delta: MetricDelta, *, kind: str = "pct") -> tuple[str, str]:
    if delta.absolute_delta is None:
        return "N/A", "N/A"
    if kind == "pct":
        abs_str = f"{delta.absolute_delta * 100:+.1f} pp"
    elif kind == "usd":
        abs_str = f"{delta.absolute_delta:+.4f}"
    elif kind == "ms":
        abs_str = f"{delta.absolute_delta:+.1f} ms"
    else:
        abs_str = f"{delta.absolute_delta:+.2f}"
    rel_str = "N/A" if delta.relative_delta_pct is None else f"{delta.relative_delta_pct:+.1f}%"
    return abs_str, rel_str


def save_comparative_report(report: ComparativeReport, run_dir: Path) -> tuple[Path, Path]:
    """Save ``report.json`` and ``comparison.md`` inside ``run_dir``."""
    run_dir.mkdir(parents=True, exist_ok=True)
    json_path = run_dir / "report.json"
    md_path = run_dir / "comparison.md"
    json_path.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(format_markdown_report(report), encoding="utf-8")
    return json_path, md_path


def format_markdown_report(report: ComparativeReport) -> str:
    """Render a neutral Baseline vs. RepoMind comparative report in Markdown."""
    m = report.manifest
    b = report.baseline
    rm = report.repomind
    d = report.deltas

    def _row(label: str, b_str: str, rm_str: str, key: str, kind: str = "pct") -> str:
        abs_s, rel_s = _fmt_delta(d[key], kind=kind)
        return f"| {label} | {b_str} | {rm_str} | {abs_s} | {rel_s} |"

    lines = [
        f"# Coding-Agent Effectiveness Evaluation: `{m.suite_name}`",
        "",
        f"- **Run ID**: `{m.run_id}`",
        f"- **Timestamp**: `{m.timestamp}`",
        f"- **Repository ID**: `{m.repository_id}`",
        f"- **Model / Version**: `{m.model}` / `{m.model_version}` (adapter=`{m.adapter}`, temp=`{m.temperature}`, seed=`{m.seed}`)",
        f"- **Execution Budget**: `max_turns={m.budget.get('max_turns')}`, `max_tool_calls={m.budget.get('max_tool_calls')}`, `timeout={m.budget.get('timeout_seconds')}s`",
        f"- **Arm Order / Repeats**: `{m.arm_order}` / `{m.repeats}`",
        f"- **Config Hash**: `{m.config_hash[:16]}...`",
        "",
        "## 1. Aggregate Comparison (Baseline vs. RepoMind)",
        "",
        "| Metric | Baseline | RepoMind | Abs Δ | Rel Δ |",
        "|---|---:|---:|---:|---:|",
        _row(
            "**Task Success Rate**",
            f"{_fmt_pct(b.task_success_rate)} ({b.succeeded_count}/{b.runs_count})",
            f"{_fmt_pct(rm.task_success_rate)} ({rm.succeeded_count}/{rm.runs_count})",
            "task_success_rate",
            "pct",
        ),
        _row(
            "Mean Test Pass Rate",
            _fmt_pct(b.mean_test_pass_rate),
            _fmt_pct(rm.mean_test_pass_rate),
            "mean_test_pass_rate",
            "pct",
        ),
        _row(
            "Constraint Violation Rate (all)",
            f"{_fmt_pct(b.constraint_violation_rate)} ({b.constraint_violation_runs}/{b.runs_count})",
            f"{_fmt_pct(rm.constraint_violation_rate)} ({rm.constraint_violation_runs}/{rm.runs_count})",
            "constraint_violation_rate",
            "pct",
        ),
        _row(
            "Critical Constraint Violation Rate",
            f"{_fmt_pct(b.critical_constraint_violation_rate)} ({b.critical_constraint_violation_runs}/{b.runs_count})",
            f"{_fmt_pct(rm.critical_constraint_violation_rate)} ({rm.critical_constraint_violation_runs}/{rm.runs_count})",
            "critical_constraint_violation_rate",
            "pct",
        ),
        _row(
            "Regression Rate",
            f"{_fmt_pct(b.regression_rate)} ({b.regression_runs}/{b.regression_applicable_runs})",
            f"{_fmt_pct(rm.regression_rate)} ({rm.regression_runs}/{rm.regression_applicable_runs})",
            "regression_rate",
            "pct",
        ),
        _row(
            "Avg Tokens / Run",
            _fmt_num(b.avg_tokens_per_run, 1),
            _fmt_num(rm.avg_tokens_per_run, 1),
            "avg_tokens_per_run",
            "num",
        ),
        _row(
            "Avg Execution Time",
            f"{b.latency_ms.get('avg_latency_ms', 0.0):.1f} ms",
            f"{rm.latency_ms.get('avg_latency_ms', 0.0):.1f} ms",
            "avg_latency_ms",
            "ms",
        ),
        _row(
            "p95 Execution Time",
            f"{b.latency_ms.get('p95_latency_ms', 0.0):.1f} ms",
            f"{rm.latency_ms.get('p95_latency_ms', 0.0):.1f} ms",
            "p95_latency_ms",
            "ms",
        ),
        _row(
            "Avg Estimated Cost / Run",
            _fmt_usd(b.avg_cost_per_run_usd),
            _fmt_usd(rm.avg_cost_per_run_usd),
            "avg_cost_per_run_usd",
            "usd",
        ),
        "",
        "## 2. Cost, Latency & MCP Usage Trade-offs",
        "",
        "| Metric | Baseline | RepoMind |",
        "|---|---:|---:|",
        f"| Total Tokens (In / Out / Cached) | {b.total_tokens} ({b.total_input_tokens}/{b.total_output_tokens}/{b.total_cached_tokens}) | {rm.total_tokens} ({rm.total_input_tokens}/{rm.total_output_tokens}/{rm.total_cached_tokens}) |",
        f"| Tokens per Solved Task | {_fmt_num(b.tokens_per_solved_task, 1)} | {_fmt_num(rm.tokens_per_solved_task, 1)} |",
        f"| Total Estimated Cost | {_fmt_usd(b.total_estimated_cost_usd)} | {_fmt_usd(rm.total_estimated_cost_usd)} |",
        f"| Cost per Solved Task | {_fmt_usd(b.cost_per_solved_task_usd)} | {_fmt_usd(rm.cost_per_solved_task_usd)} |",
        f"| MCP Calls (runs using MCP) | 0 (0/{b.runs_count}) | {rm.total_mcp_calls} ({rm.runs_using_mcp}/{rm.runs_count}) |",
        f"| Expected Memory Hit Rate (diagnostic) | — | {_fmt_pct(rm.expected_memory_hit_rate)} |",
    ]

    if b.mean_subjective_score is not None or rm.mean_subjective_score is not None:
        lines.append(
            f"| Subjective LLM-as-Judge Score (supplement) | {_fmt_num(b.mean_subjective_score, 3)} | {_fmt_num(rm.mean_subjective_score, 3)} |"
        )

    if report.category_breakdown:
        lines.extend(
            [
                "",
                "## 3. Per-Category Breakdown",
                "",
                "| Category | Baseline Success | RepoMind Success | Abs Δ | Baseline Viol Rate | RepoMind Viol Rate |",
                "|---|---:|---:|---:|---:|---:|",
            ]
        )
        for cat, data in report.category_breakdown.items():
            cb = data["baseline"]
            cr = data["repomind"]
            sr_d = MetricDelta.model_validate(data["success_rate_delta"])
            abs_s, _ = _fmt_delta(sr_d, kind="pct")
            lines.append(
                f"| `{cat}` | {_fmt_pct(cb['task_success_rate'])} ({cb['succeeded_count']}/{cb['runs_count']}) "
                f"| {_fmt_pct(cr['task_success_rate'])} ({cr['succeeded_count']}/{cr['runs_count']}) "
                f"| {abs_s} | {_fmt_pct(cb['constraint_violation_rate'])} | {_fmt_pct(cr['constraint_violation_rate'])} |"
            )

    lines.extend(
        [
            "",
            "## 4. Per-Task Comparison Matrix",
            "",
            "| Task | Category | Rep | Outcome | Base Pass | RM Pass | Base Tok | RM Tok | Δ Tok | RM MCP Calls |",
            "|---|---|---:|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for pair in report.task_pairs:
        bp = "✅" if (pair.baseline and pair.baseline.task_succeeded) else "❌"
        rp = "✅" if (pair.repomind and pair.repomind.task_succeeded) else "❌"
        bt = pair.baseline.tokens.total_tokens if pair.baseline else 0
        rt = pair.repomind.tokens.total_tokens if pair.repomind else 0
        td = f"{pair.token_delta:+d}" if pair.token_delta is not None else "N/A"
        mc = pair.repomind.mcp_call_count if pair.repomind else 0
        lines.append(
            f"| `{pair.task_id}` | `{pair.category}` | {pair.repeat_index} | `{pair.outcome_change}` "
            f"| {bp} | {rp} | {bt} | {rt} | {td} | {mc} |"
        )

    lines.extend(["", "## 5. Failed Task Analysis", ""])
    if not report.failed_runs:
        lines.append("No failed runs recorded.")
    else:
        for fr in report.failed_runs:
            reasons = ", ".join(fr.failure_reasons) if fr.failure_reasons else "unknown"
            details: list[str] = []
            if fr.error:
                details.append(f"error={fr.error}")
            if fr.validation.patch_apply_error:
                details.append(f"patch_apply={fr.validation.patch_apply_error}")
            if fr.validation.target_tests and fr.validation.target_tests.failed_test_ids:
                details.append(f"failed_tests={fr.validation.target_tests.failed_test_ids[:5]}")
            for cv in fr.validation.all_constraint_violations:
                details.append(f"constraint[{cv.id}]: {cv.evidence}")
            detail_str = "; ".join(details) if details else "see validation.json"
            lines.append(
                f"- **`{fr.task_id}` (r{fr.repeat_index}, `{fr.arm}`)**: `{reasons}` — {detail_str}"
            )

    lines.append("")
    return "\n".join(lines)


def format_terminal_summary(
    report: ComparativeReport,
    *,
    json_path: Path | None = None,
    md_path: Path | None = None,
) -> str:
    """Format a concise human-readable terminal summary."""
    m = report.manifest
    b = report.baseline
    rm = report.repomind
    lines = [
        "=" * 72,
        f"RepoMind Coding-Agent Evaluation: {m.suite_name}",
        "=" * 72,
        f"Run ID          : {m.run_id}",
        f"Model / Version : {m.model} / {m.model_version} (adapter={m.adapter})",
        f"Repository ID   : {m.repository_id}",
        "-" * 72,
        f"Task Success    : Base={_fmt_pct(b.task_success_rate)} ({b.succeeded_count}/{b.runs_count}) "
        f"| RM={_fmt_pct(rm.task_success_rate)} ({rm.succeeded_count}/{rm.runs_count})",
        f"Test Pass Rate  : Base={_fmt_pct(b.mean_test_pass_rate)} | RM={_fmt_pct(rm.mean_test_pass_rate)}",
        f"Constraint Viol : Base={_fmt_pct(b.constraint_violation_rate)} | RM={_fmt_pct(rm.constraint_violation_rate)}",
        f"Regression Rate : Base={_fmt_pct(b.regression_rate)} | RM={_fmt_pct(rm.regression_rate)}",
        f"Avg Tokens/Run  : Base={_fmt_num(b.avg_tokens_per_run, 1)} | RM={_fmt_num(rm.avg_tokens_per_run, 1)}",
        f"Avg Latency     : Base={b.latency_ms.get('avg_latency_ms', 0.0):.1f}ms "
        f"| RM={rm.latency_ms.get('avg_latency_ms', 0.0):.1f}ms",
        f"MCP Usage (RM)  : {rm.total_mcp_calls} calls across {rm.runs_using_mcp}/{rm.runs_count} runs",
        f"Failed Runs     : {len(report.failed_runs)}",
    ]
    if json_path is not None:
        lines.append(f"Saved JSON      : {json_path}")
    if md_path is not None:
        lines.append(f"Saved Markdown  : {md_path}")
    lines.append("=" * 72)
    return "\n".join(lines)
