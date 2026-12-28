# RepoMind Coding-Agent Effectiveness Evaluation

Second evaluation layer measuring whether enabling RepoMind MCP actually improves coding-agent performance compared to an identical baseline coding agent without RepoMind MCP.

This layer is **strictly separate** from the retrieval evaluation framework (`evaluation/datasets/`, `evaluation/metrics/retrieval.py`, `evaluation/runners/`). It reuses only shared pure utilities (`compute_latency_stats`) and launches the unmodified `repomind.mcp` stdio server.

## Structure

```text
evaluation/agent/
  config.yaml                # Model, version, budget, MCP command, pricing (no secrets)
  tasks/
    schema.py                # Pydantic schemas for tasks, constraints, validation specs
    example_task.json        # Template task suite targeting C:\Vijay_Projects\rq
  adapters/
    base.py                  # AgentAdapter Protocol & result models
    workspace_tools.py       # Identical workspace tools shared by both arms
    mcp_client.py            # Async stdio MCP client for `python -m repomind.mcp`
    genai_agent.py           # Lightweight google-genai tool-calling loop
    mock_agent.py            # Deterministic offline adapter for unit tests
  orchestrator/
    config.py                # YAML config loader & SHA-256 config hashing
    workspace.py             # Detached git worktree isolation & diff capture/apply
    validator.py             # Independent pytest JUnit XML, regression & constraint checker
    judge.py                 # Optional LLM-as-judge (disabled by default; separate score)
    runner.py                # Paired Baseline vs. RepoMind orchestrator
  metrics/
    effectiveness.py         # Pure-function metrics & neutral A/B deltas
  reporting/
    reporter.py              # report.json, comparison.md, and terminal summary
  run_agent_eval.py          # CLI entrypoint
  results/                   # Per-run manifests, reports, patches, transcripts, validation
```

## Quick Start

1. Ensure `GOOGLE_API_KEY` (or `GEMINI_API_KEY`) and `REPOMIND_DATABASE_URL` are set in your environment. Never store secrets in `config.yaml`.
2. Pin exact `commit_sha`, `target_test_command`, and `regression_test_command` values in your task suite JSON (see [example_task.json](tasks/example_task.json)).
3. Run the evaluation from the repository root:

```bash
# Run with default config (evaluation/agent/config.yaml)
python -m evaluation.agent.run_agent_eval

# Run a specific task suite JSON file
python -m evaluation.agent.run_agent_eval --tasks evaluation/agent/tasks/example_task.json

# Override adapter/model/repeats
python -m evaluation.agent.run_agent_eval --tasks path/to/suite.json --adapter genai --model gemini-2.5-pro --repeats 3

# Offline dry run (no API calls)
python -m evaluation.agent.run_agent_eval --adapter mock --no-save
```

## Reproducibility & Fairness Controls

- Both `baseline` and `repomind` arms run with identical `model`, `model_version`, `temperature`, `seed`, `system_instructions`, `budget`, and `commit_sha`.
- Every `(task, repeat, arm)` executes inside a fresh detached `git worktree`.
- Validation applies the captured `patch.diff` onto a separate clean checkout so agents cannot tamper with the validation environment.
- Arm execution order defaults to `alternating` to eliminate ordering bias.
- Every run saves `manifest.json` (config hash, model version, Python/git versions), `report.json`, `comparison.md`, and per-arm `patch.diff`, `transcript.json`, and `validation.json`.

## Metrics

- **Task Success Rate**: All target tests pass + zero regressions + zero critical constraint violations + no agent error/timeout.
- **Test Pass Rate**: Mean per-task passed/total target tests (parsed deterministically from pytest JUnit XML).
- **Engineering Constraint Violation Rate**: Deterministic checks (`forbidden_pattern`, `required_pattern`, `forbidden_file_change`, `allowed_files_only`, `max_changed_lines`, `max_changed_files`, `custom_command`).
- **Regression Rate**: Fraction of regression-enabled runs where `regression_test_command` fails.
- **Token Consumption & Cost**: Input, output, cached, total tokens, tokens per solved task, and optional USD estimates.
- **Execution Time**: Total wall-clock, LLM, and tool timings with avg / p95 statistics.
- **Optional LLM-as-Judge**: Disabled by default (`judge.enabled: false`). When enabled, scores are stored strictly under `subjective_evaluation` and never affect deterministic metrics.
