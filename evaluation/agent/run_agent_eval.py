"""CLI entrypoint for running paired Baseline vs. RepoMind coding-agent evaluations."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

from evaluation.agent.adapters.base import AgentAdapter
from evaluation.agent.adapters.genai_agent import GenAIAgentAdapter
from evaluation.agent.adapters.mock_agent import MockAgentAdapter
from evaluation.agent.metrics.effectiveness import build_comparative_report
from evaluation.agent.orchestrator.config import AgentEvalConfig, load_agent_eval_config
from evaluation.agent.orchestrator.runner import run_task_suite
from evaluation.agent.reporting.reporter import format_terminal_summary, save_comparative_report
from evaluation.agent.tasks.schema import discover_task_files, load_task_suite


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for coding-agent evaluations."""
    parser = argparse.ArgumentParser(
        description="Evaluate coding-agent effectiveness: Baseline vs. RepoMind MCP."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("evaluation/agent/config.yaml"),
        help="Path to YAML configuration file.",
    )
    parser.add_argument(
        "--tasks",
        type=Path,
        default=None,
        help="Path to a task suite JSON file or directory. Defaults to config tasks_path.",
    )
    parser.add_argument(
        "--adapter",
        choices=("genai", "mock"),
        default=None,
        help="Override adapter configured in YAML (use 'mock' for offline dry runs).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Override model name.",
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=None,
        help="Override number of repeats per task.",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Skip persisting run artifacts and reports to disk.",
    )
    return parser


def _build_adapter(config: AgentEvalConfig) -> AgentAdapter:
    if config.adapter == "mock":
        return MockAgentAdapter()
    return GenAIAgentAdapter()


async def _async_main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_agent_eval_config(args.config)

    updates: dict[str, object] = {}
    if args.adapter is not None:
        updates["adapter"] = args.adapter
    if args.model is not None:
        updates["model"] = args.model
        updates["model_version"] = args.model
    if args.repeats is not None:
        updates["repeats"] = args.repeats
    if updates:
        config = config.model_copy(update=updates)

    tasks_target = args.tasks if args.tasks is not None else Path(config.tasks_path)
    task_files = discover_task_files(tasks_target)
    if not task_files:
        print(f"No task suite JSON files found at: {tasks_target}", file=sys.stderr)
        return 1

    adapter = _build_adapter(config)
    for task_file in task_files:
        suite = load_task_suite(task_file)
        manifest, records, run_dir = await run_task_suite(
            suite,
            config,
            adapter,
            suite_file=str(task_file),
            save_artifacts=not args.no_save,
        )
        report = build_comparative_report(manifest, records)
        json_path: Path | None = None
        md_path: Path | None = None
        if run_dir is not None:
            json_path, md_path = save_comparative_report(report, run_dir)
        print(format_terminal_summary(report, json_path=json_path, md_path=md_path))

    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(_async_main(argv))


if __name__ == "__main__":
    raise SystemExit(main())
