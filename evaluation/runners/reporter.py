"""JSON persistence and readable terminal summary formatting for evaluation reports."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from evaluation.runners.evaluator import EvaluationReport

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _fmt_metric(value: float | None) -> str:
    return "N/A" if value is None else f"{value:.4f}"


def save_report(report: EvaluationReport, results_dir: Path) -> Path:
    """Save an evaluation report as a timestamped JSON file."""
    results_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _SAFE_NAME_RE.sub("_", report.dataset_name).strip("_") or "dataset"
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    output_path = results_dir / f"eval_{safe_name}_{ts}.json"

    # Avoid overwriting if two datasets finish in the same second.
    counter = 1
    while output_path.exists():
        output_path = results_dir / f"eval_{safe_name}_{ts}_{counter}.json"
        counter += 1

    output_path.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2) + "\n",
        encoding="utf-8",
    )
    return output_path


def format_terminal_summary(report: EvaluationReport, saved_path: Path | None = None) -> str:
    """Format a concise human-readable terminal summary for an evaluation report."""
    s = report.summary
    lat = report.latency
    lines = [
        "=" * 68,
        f"RepoMind Retrieval Evaluation: {report.dataset_name}",
        "=" * 68,
        f"Timestamp     : {report.timestamp}",
        f"Repository ID : {report.repository_id}",
        f"Top-K         : {report.top_k}",
        f"Endpoint      : {report.config.get('api_base_url')}"
        f"{report.config.get('search_endpoint')}",
        "-" * 68,
        "Aggregate Metrics:",
        f"  Queries     : {s['total_queries']} total "
        f"({s['positive_queries']} positive, {s['negative_queries']} negative, "
        f"{s['error_count']} errors)",
        f"  Passed      : {s['passed_count']} / {s['total_queries']}",
        f"  Hit Rate@K  : {_fmt_metric(s.get('hit_rate_at_k'))} "
        f"(over {s['positive_evaluated']} positive queries)",
        f"  Recall@K    : {_fmt_metric(s['recall_at_k'])}",
        f"  Precision@K : {_fmt_metric(s['precision_at_k'])}",
        f"  MRR         : {_fmt_metric(s['mrr'])}",
        f"  nDCG@K      : {_fmt_metric(s['ndcg_at_k'])}",
        f"  Neg Acc     : {_fmt_metric(s['negative_accuracy'])} "
        f"(over {s['negative_evaluated']} negative queries)",
        f"  FP Rate     : {_fmt_metric(s.get('false_positive_rate'))}",
        f"  Filter Viol : {s['filter_violation_queries']} queries",
        "-" * 68,
        "Latency (ms):",
        f"  Avg         : {lat['avg_latency_ms']:.3f} ms",
        f"  p95         : {lat['p95_latency_ms']:.3f} ms",
        f"  Min / Max   : {lat['min_latency_ms']:.3f} / {lat['max_latency_ms']:.3f} ms",
    ]

    if report.category_metrics:
        lines.extend(["-" * 68, "By Category:"])
        for cat, cm in report.category_metrics.items():
            if cm["negative_queries"] > 0 and cm["positive_queries"] == 0:
                lines.append(
                    f"  {cat:<22} n={cm['total_queries']:<3} "
                    f"neg_acc={_fmt_metric(cm['negative_accuracy'])} "
                    f"errors={cm['error_count']}"
                )
            else:
                lines.append(
                    f"  {cat:<22} n={cm['total_queries']:<3} "
                    f"R@K={_fmt_metric(cm['recall_at_k'])} "
                    f"P@K={_fmt_metric(cm['precision_at_k'])} "
                    f"MRR={_fmt_metric(cm['mrr'])} "
                    f"nDCG={_fmt_metric(cm['ndcg_at_k'])} "
                    f"errors={cm['error_count']}"
                )

    if report.failed_cases:
        lines.extend(["-" * 68, f"Failed Cases ({len(report.failed_cases)}):"])
        for fc in report.failed_cases:
            reasons = ", ".join(fc.failure_reasons)
            detail = fc.error if fc.error else (
                f"expected={fc.expected_memory_ids} retrieved={fc.retrieved_memory_ids}"
            )
            lines.append(f"  [{fc.id}] ({fc.category}) {reasons}: {detail}")

    if saved_path is not None:
        lines.extend(["-" * 68, f"Saved JSON    : {saved_path}"])

    lines.append("=" * 68)
    return "\n".join(lines)
