"""Pure functions for coding-agent effectiveness metrics and Baseline vs. RepoMind deltas.

Reuses ``compute_latency_stats`` and ``compute_percentile`` from the existing
retrieval evaluation layer without modifying it.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from evaluation.agent.orchestrator.runner import ArmEvaluationRecord, RunManifest
from evaluation.metrics.retrieval import compute_latency_stats


class MetricDelta(BaseModel):
    """Absolute and relative difference (RepoMind - Baseline)."""

    baseline: float | None = None
    repomind: float | None = None
    absolute_delta: float | None = None
    relative_delta_pct: float | None = None


class ArmAggregateMetrics(BaseModel):
    """Aggregated deterministic metrics for a single experimental arm."""

    arm: str
    runs_count: int = 0
    succeeded_count: int = 0
    task_success_rate: float | None = None
    mean_test_pass_rate: float | None = None
    micro_test_pass_rate: float | None = None
    total_target_tests: int = 0
    passed_target_tests: int = 0
    constraint_violation_runs: int = 0
    constraint_violation_rate: float | None = None
    critical_constraint_violation_runs: int = 0
    critical_constraint_violation_rate: float | None = None
    regression_applicable_runs: int = 0
    regression_runs: int = 0
    regression_rate: float | None = None
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cached_tokens: int = 0
    total_tokens: int = 0
    avg_tokens_per_run: float | None = None
    tokens_per_solved_task: float | None = None
    total_estimated_cost_usd: float | None = None
    avg_cost_per_run_usd: float | None = None
    cost_per_solved_task_usd: float | None = None
    latency_ms: dict[str, float | int] = Field(default_factory=dict)
    total_mcp_calls: int = 0
    runs_using_mcp: int = 0
    expected_memory_hit_rate: float | None = None
    mean_subjective_score: float | None = None


class PairComparison(BaseModel):
    """Side-by-side comparison for one (task_id, repeat_index) pair."""

    task_id: str
    task_title: str
    category: str
    repeat_index: int
    baseline: ArmEvaluationRecord | None = None
    repomind: ArmEvaluationRecord | None = None
    outcome_change: str = "incomplete"
    token_delta: int | None = None
    duration_delta_ms: float | None = None


class ComparativeReport(BaseModel):
    """Complete comparative evaluation report for Baseline vs. RepoMind."""

    manifest: RunManifest
    baseline: ArmAggregateMetrics
    repomind: ArmAggregateMetrics
    deltas: dict[str, MetricDelta]
    category_breakdown: dict[str, dict[str, Any]]
    task_pairs: list[PairComparison]
    failed_runs: list[ArmEvaluationRecord]


def _round_or_none(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def compute_delta(baseline: float | None, repomind: float | None, digits: int = 4) -> MetricDelta:
    """Compute absolute and relative (%) change from baseline to repomind."""
    if baseline is None or repomind is None:
        return MetricDelta(baseline=baseline, repomind=repomind)
    abs_delta = round(repomind - baseline, digits)
    rel_pct: float | None = None
    if baseline != 0.0:
        rel_pct = round(((repomind - baseline) / abs(baseline)) * 100.0, 2)
    return MetricDelta(
        baseline=round(baseline, digits),
        repomind=round(repomind, digits),
        absolute_delta=abs_delta,
        relative_delta_pct=rel_pct,
    )


def compute_arm_aggregates(arm: str, records: list[ArmEvaluationRecord]) -> ArmAggregateMetrics:
    """Compute aggregate effectiveness, cost, latency, and MCP metrics for one arm."""
    n = len(records)
    if n == 0:
        return ArmAggregateMetrics(arm=arm, latency_ms=compute_latency_stats([]))

    succeeded = sum(1 for r in records if r.task_succeeded)
    test_rates = [r.test_pass_rate for r in records if r.test_pass_rate is not None]
    total_tests = sum(
        r.validation.target_tests.total for r in records if r.validation.target_tests is not None
    )
    passed_tests = sum(
        r.validation.target_tests.passed for r in records if r.validation.target_tests is not None
    )
    micro_pass = (passed_tests / total_tests) if total_tests > 0 else None

    any_viol = sum(1 for r in records if r.has_constraint_violation)
    crit_viol = sum(1 for r in records if r.has_critical_constraint_violation)

    reg_applicable = [r for r in records if r.validation.regression_tests is not None]
    reg_failed = sum(1 for r in reg_applicable if r.has_regression)
    reg_rate = (reg_failed / len(reg_applicable)) if reg_applicable else None

    in_tok = sum(r.tokens.input_tokens for r in records)
    out_tok = sum(r.tokens.output_tokens for r in records)
    cached_tok = sum(r.tokens.cached_tokens for r in records)
    tot_tok = sum(r.tokens.total_tokens for r in records)
    avg_tok = tot_tok / n
    tok_per_solved = (tot_tok / succeeded) if succeeded > 0 else None

    costs = [r.estimated_cost_usd for r in records if r.estimated_cost_usd is not None]
    total_cost = round(sum(costs), 6) if costs else None
    avg_cost = round(sum(costs) / len(costs), 6) if costs else None
    cost_per_solved = round(sum(costs) / succeeded, 6) if (costs and succeeded > 0) else None

    latencies = [r.total_duration_ms for r in records]

    total_mcp_calls = sum(r.mcp_call_count for r in records)
    runs_using_mcp = sum(1 for r in records if r.mcp_call_count > 0)
    runs_with_expected_mem = [r for r in records if r.expected_memory_ids]
    mem_hit_rate: float | None = None
    if runs_with_expected_mem:
        mem_hit_rate = sum(1 for r in runs_with_expected_mem if r.expected_memory_ids_hit) / len(
            runs_with_expected_mem
        )

    subj_scores = [
        r.subjective_evaluation.overall_score
        for r in records
        if r.subjective_evaluation is not None and r.subjective_evaluation.overall_score is not None
    ]

    return ArmAggregateMetrics(
        arm=arm,
        runs_count=n,
        succeeded_count=succeeded,
        task_success_rate=_round_or_none(succeeded / n),
        mean_test_pass_rate=_round_or_none(
            sum(test_rates) / len(test_rates) if test_rates else None
        ),
        micro_test_pass_rate=_round_or_none(micro_pass),
        total_target_tests=total_tests,
        passed_target_tests=passed_tests,
        constraint_violation_runs=any_viol,
        constraint_violation_rate=_round_or_none(any_viol / n),
        critical_constraint_violation_runs=crit_viol,
        critical_constraint_violation_rate=_round_or_none(crit_viol / n),
        regression_applicable_runs=len(reg_applicable),
        regression_runs=reg_failed,
        regression_rate=_round_or_none(reg_rate),
        total_input_tokens=in_tok,
        total_output_tokens=out_tok,
        total_cached_tokens=cached_tok,
        total_tokens=tot_tok,
        avg_tokens_per_run=_round_or_none(avg_tok, 2),
        tokens_per_solved_task=_round_or_none(tok_per_solved, 2),
        total_estimated_cost_usd=total_cost,
        avg_cost_per_run_usd=avg_cost,
        cost_per_solved_task_usd=cost_per_solved,
        latency_ms=compute_latency_stats(latencies),
        total_mcp_calls=total_mcp_calls,
        runs_using_mcp=runs_using_mcp,
        expected_memory_hit_rate=_round_or_none(mem_hit_rate),
        mean_subjective_score=_round_or_none(
            sum(subj_scores) / len(subj_scores) if subj_scores else None
        ),
    )


def _classify_pair_change(
    baseline: ArmEvaluationRecord | None,
    repomind: ArmEvaluationRecord | None,
) -> str:
    if baseline is None or repomind is None:
        return "incomplete"
    if not baseline.task_succeeded and repomind.task_succeeded:
        return "improved"
    if baseline.task_succeeded and not repomind.task_succeeded:
        return "regressed"
    if baseline.task_succeeded and repomind.task_succeeded:
        return "both_passed"
    return "both_failed"


def build_comparative_report(
    manifest: RunManifest,
    records: list[ArmEvaluationRecord],
) -> ComparativeReport:
    """Build a complete neutral Baseline vs. RepoMind comparative report."""
    base_records = [r for r in records if r.arm == "baseline"]
    rm_records = [r for r in records if r.arm == "repomind"]

    base_agg = compute_arm_aggregates("baseline", base_records)
    rm_agg = compute_arm_aggregates("repomind", rm_records)

    deltas: dict[str, MetricDelta] = {
        "task_success_rate": compute_delta(base_agg.task_success_rate, rm_agg.task_success_rate),
        "mean_test_pass_rate": compute_delta(
            base_agg.mean_test_pass_rate, rm_agg.mean_test_pass_rate
        ),
        "constraint_violation_rate": compute_delta(
            base_agg.constraint_violation_rate, rm_agg.constraint_violation_rate
        ),
        "critical_constraint_violation_rate": compute_delta(
            base_agg.critical_constraint_violation_rate,
            rm_agg.critical_constraint_violation_rate,
        ),
        "regression_rate": compute_delta(base_agg.regression_rate, rm_agg.regression_rate),
        "avg_tokens_per_run": compute_delta(
            base_agg.avg_tokens_per_run, rm_agg.avg_tokens_per_run, digits=2
        ),
        "avg_latency_ms": compute_delta(
            float(base_agg.latency_ms.get("avg_latency_ms", 0.0)),
            float(rm_agg.latency_ms.get("avg_latency_ms", 0.0)),
            digits=3,
        ),
        "p95_latency_ms": compute_delta(
            float(base_agg.latency_ms.get("p95_latency_ms", 0.0)),
            float(rm_agg.latency_ms.get("p95_latency_ms", 0.0)),
            digits=3,
        ),
        "avg_cost_per_run_usd": compute_delta(
            base_agg.avg_cost_per_run_usd, rm_agg.avg_cost_per_run_usd, digits=6
        ),
    }

    categories = sorted({r.category for r in records})
    category_breakdown: dict[str, dict[str, Any]] = {}
    for cat in categories:
        cat_base = compute_arm_aggregates(
            "baseline", [r for r in base_records if r.category == cat]
        )
        cat_rm = compute_arm_aggregates("repomind", [r for r in rm_records if r.category == cat])
        category_breakdown[cat] = {
            "baseline": cat_base.model_dump(mode="json"),
            "repomind": cat_rm.model_dump(mode="json"),
            "success_rate_delta": compute_delta(
                cat_base.task_success_rate, cat_rm.task_success_rate
            ).model_dump(mode="json"),
            "constraint_violation_rate_delta": compute_delta(
                cat_base.constraint_violation_rate, cat_rm.constraint_violation_rate
            ).model_dump(mode="json"),
        }

    pair_map: dict[tuple[str, int], dict[str, ArmEvaluationRecord]] = {}
    order: list[tuple[str, int]] = []
    for rec in records:
        key = (rec.task_id, rec.repeat_index)
        if key not in pair_map:
            pair_map[key] = {}
            order.append(key)
        pair_map[key][rec.arm] = rec

    task_pairs: list[PairComparison] = []
    for task_id, repeat_idx in order:
        bucket = pair_map[(task_id, repeat_idx)]
        b = bucket.get("baseline")
        rm = bucket.get("repomind")
        sample = b or rm
        assert sample is not None
        task_pairs.append(
            PairComparison(
                task_id=task_id,
                task_title=sample.task_title,
                category=sample.category,
                repeat_index=repeat_idx,
                baseline=b,
                repomind=rm,
                outcome_change=_classify_pair_change(b, rm),
                token_delta=(
                    rm.tokens.total_tokens - b.tokens.total_tokens if (b and rm) else None
                ),
                duration_delta_ms=(
                    round(rm.total_duration_ms - b.total_duration_ms, 3) if (b and rm) else None
                ),
            )
        )

    failed_runs = [r for r in records if not r.task_succeeded]
    return ComparativeReport(
        manifest=manifest,
        baseline=base_agg,
        repomind=rm_agg,
        deltas=deltas,
        category_breakdown=category_breakdown,
        task_pairs=task_pairs,
        failed_runs=failed_runs,
    )
