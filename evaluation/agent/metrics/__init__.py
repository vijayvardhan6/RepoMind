"""Pure-function metrics and comparison utilities for coding-agent evaluation."""

from evaluation.agent.metrics.effectiveness import (
    ArmAggregateMetrics,
    ComparativeReport,
    MetricDelta,
    PairComparison,
    build_comparative_report,
    compute_arm_aggregates,
    compute_delta,
)

__all__ = [
    "ArmAggregateMetrics",
    "ComparativeReport",
    "MetricDelta",
    "PairComparison",
    "build_comparative_report",
    "compute_arm_aggregates",
    "compute_delta",
]
