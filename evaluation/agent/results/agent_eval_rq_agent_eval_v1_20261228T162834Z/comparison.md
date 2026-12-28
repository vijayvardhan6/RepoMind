# Coding-Agent Effectiveness Evaluation: `rq_agent_eval_v1`

- **Run ID**: `agent_eval_rq_agent_eval_v1_20261228T162834Z`
- **Timestamp**: `2026-12-28T16:28:34.208330+00:00`
- **Repository ID**: `rq`
- **Model / Version**: `gemini-3.5-flash` / `gemini-3.5-flash` (adapter=`genai`, temp=`0.0`, seed=`42`)
- **Execution Budget**: `max_turns=10`, `max_tool_calls=20`, `timeout=180.0s`
- **Arm Order / Repeats**: `alternating` / `1`
- **Config Hash**: `59b45484f2ed2a0d...`

## 1. Aggregate Comparison (Baseline vs. RepoMind)

| Metric | Baseline | RepoMind | Abs Δ | Rel Δ |
|---|---:|---:|---:|---:|
| **Task Success Rate** | 0.0% (0/2) | 0.0% (0/2) | +0.0 pp | N/A |
| Mean Test Pass Rate | 0.0% | 0.0% | +0.0 pp | N/A |
| Constraint Violation Rate (all) | 0.0% (0/2) | 0.0% (0/2) | +0.0 pp | N/A |
| Critical Constraint Violation Rate | 0.0% (0/2) | 0.0% (0/2) | +0.0 pp | N/A |
| Regression Rate | 0.0% (0/2) | 0.0% (0/2) | +0.0 pp | N/A |
| Avg Tokens / Run | 800.5 | 868.0 | +67.50 | +8.4% |
| Avg Execution Time | 12309.1 ms | 53636.0 ms | +41327.0 ms | +335.7% |
| p95 Execution Time | 13270.4 ms | 100989.5 ms | +87719.0 ms | +661.0% |
| Avg Estimated Cost / Run | N/A | N/A | N/A | N/A |

## 2. Cost, Latency & MCP Usage Trade-offs

| Metric | Baseline | RepoMind |
|---|---:|---:|
| Total Tokens (In / Out / Cached) | 1601 (1334/35/0) | 1736 (1593/17/0) |
| Tokens per Solved Task | N/A | N/A |
| Total Estimated Cost | N/A | N/A |
| Cost per Solved Task | N/A | N/A |
| MCP Calls (runs using MCP) | 0 (0/2) | 0 (0/2) |
| Expected Memory Hit Rate (diagnostic) | — | 0.0% |

## 3. Per-Category Breakdown

| Category | Baseline Success | RepoMind Success | Abs Δ | Baseline Viol Rate | RepoMind Viol Rate |
|---|---:|---:|---:|---:|---:|
| `lifecycle_correctness` | 0.0% (0/1) | 0.0% (0/1) | +0.0 pp | 0.0% | 0.0% |
| `security` | 0.0% (0/1) | 0.0% (0/1) | +0.0 pp | 0.0% | 0.0% |

## 4. Per-Task Comparison Matrix

| Task | Category | Rep | Outcome | Base Pass | RM Pass | Base Tok | RM Tok | Δ Tok | RM MCP Calls |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|
| `rq-intermediate-001` | `lifecycle_correctness` | 1 | `both_failed` | ❌ | ❌ | 769 | 1736 | +967 | 0 |
| `rq-serializer-001` | `security` | 1 | `both_failed` | ❌ | ❌ | 832 | 0 | -832 | 0 |

## 5. Failed Task Analysis

- **`rq-intermediate-001` (r1, `repomind`)**: `agent_error, test_failure` — error=ClientError: 400 INVALID_ARGUMENT. {'error': {'code': 400, 'message': "Role 'tool' is not supported. Please use a valid role: user, model.", 'status': 'INVALID_ARGUMENT'}}; failed_tests=['evaluation.agent.tasks.rq.validators.test_intermediate_target::test_remove_deletes_first_seen_metadata', 'evaluation.agent.tasks.rq.validators.test_intermediate_target::test_remove_preserves_other_job_first_seen']
- **`rq-intermediate-001` (r1, `baseline`)**: `agent_error, test_failure` — error=ClientError: 400 INVALID_ARGUMENT. {'error': {'code': 400, 'message': "Role 'tool' is not supported. Please use a valid role: user, model.", 'status': 'INVALID_ARGUMENT'}}; failed_tests=['evaluation.agent.tasks.rq.validators.test_intermediate_target::test_remove_deletes_first_seen_metadata', 'evaluation.agent.tasks.rq.validators.test_intermediate_target::test_remove_preserves_other_job_first_seen']
- **`rq-serializer-001` (r1, `baseline`)**: `agent_error, test_failure` — error=ClientError: 400 INVALID_ARGUMENT. {'error': {'code': 400, 'message': "Role 'tool' is not supported. Please use a valid role: user, model.", 'status': 'INVALID_ARGUMENT'}}; failed_tests=['evaluation.agent.tasks.rq.validators.test_serializer_target::test_is_safe_serializer_classification']
- **`rq-serializer-001` (r1, `repomind`)**: `agent_error, test_failure` — error=ServerError: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.', 'status': 'UNAVAILABLE'}}; failed_tests=['evaluation.agent.tasks.rq.validators.test_serializer_target::test_is_safe_serializer_classification']
