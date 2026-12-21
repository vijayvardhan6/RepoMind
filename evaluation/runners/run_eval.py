"""CLI entrypoint for running RepoMind retrieval evaluations."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from evaluation.datasets.schema import discover_dataset_files, load_dataset
from evaluation.runners.config import load_config
from evaluation.runners.evaluator import evaluate_dataset
from evaluation.runners.reporter import format_terminal_summary, save_report


def build_parser() -> argparse.ArgumentParser:
    """Create the command-line argument parser."""
    parser = argparse.ArgumentParser(
        description="Evaluate RepoMind memory retrieval quality using golden datasets."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("evaluation/config.yaml"),
        help="Path to YAML evaluation configuration file.",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=None,
        help="Path to a single dataset JSON file or directory. Defaults to config dataset_path.",
    )
    parser.add_argument(
        "--repository-id",
        type=str,
        default=None,
        help="Override repository_id sent to the search API.",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=None,
        help="Override Top-K value sent to the search API.",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Print terminal summary without writing JSON results to disk.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Execute evaluation for one or all configured datasets."""
    args = build_parser().parse_args(argv)
    config = load_config(args.config)

    dataset_target = args.dataset if args.dataset is not None else Path(config.dataset_path)
    dataset_files = discover_dataset_files(dataset_target)
    if not dataset_files:
        print(f"No dataset JSON files found at: {dataset_target}", file=sys.stderr)
        return 1

    results_dir = Path(config.results_dir)
    for dataset_file in dataset_files:
        dataset = load_dataset(dataset_file)
        report = evaluate_dataset(
            dataset,
            config,
            repository_id=args.repository_id,
            top_k=args.top_k,
            dataset_file=str(dataset_file),
        )
        saved_path = None if args.no_save else save_report(report, results_dir)
        print(format_terminal_summary(report, saved_path=saved_path))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
