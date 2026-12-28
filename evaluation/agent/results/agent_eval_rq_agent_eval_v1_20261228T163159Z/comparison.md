# Coding-Agent Effectiveness Evaluation: `rq_agent_eval_v1`

- **Run ID**: `agent_eval_rq_agent_eval_v1_20261228T163159Z`
- **Timestamp**: `2026-12-28T16:31:59.693872+00:00`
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
| Avg Tokens / Run | 10034.0 | 8210.5 | -1823.50 | -18.2% |
| Avg Execution Time | 123300.4 ms | 93221.8 ms | -30078.6 ms | -24.4% |
| p95 Execution Time | 176875.6 ms | 171322.9 ms | -5552.6 ms | -3.1% |
| Avg Estimated Cost / Run | N/A | N/A | N/A | N/A |

## 2. Cost, Latency & MCP Usage Trade-offs

| Metric | Baseline | RepoMind |
|---|---:|---:|
| Total Tokens (In / Out / Cached) | 20068 (19255/145/0) | 16421 (16022/100/0) |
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
| `rq-intermediate-001` | `lifecycle_correctness` | 1 | `both_failed` | ❌ | ❌ | 19228 | 16421 | -2807 | 0 |
| `rq-serializer-001` | `security` | 1 | `both_failed` | ❌ | ❌ | 840 | 0 | -840 | 0 |

## 5. Failed Task Analysis

- **`rq-intermediate-001` (r1, `repomind`)**: `timeout, test_failure` — error=Run exceeded timeout of 180.0s.; failed_tests=['evaluation.agent.tasks.rq.validators.test_intermediate_target::test_remove_deletes_first_seen_metadata', 'evaluation.agent.tasks.rq.validators.test_intermediate_target::test_remove_preserves_other_job_first_seen']
- **`rq-intermediate-001` (r1, `baseline`)**: `timeout, test_failure` — error=Run exceeded timeout of 180.0s.; failed_tests=['evaluation.agent.tasks.rq.validators.test_intermediate_target::test_remove_deletes_first_seen_metadata', 'evaluation.agent.tasks.rq.validators.test_intermediate_target::test_remove_preserves_other_job_first_seen']
- **`rq-serializer-001` (r1, `baseline`)**: `agent_error, test_failure` — error=ClientError: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. \n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 20, model: gemini-3.6-flash, description: Generate content requests per day limit exceeded on Free Tier. See https://aistudio.google.com/docs/rate-limits.\nPlease retry in 15h20m21.087371101s.', 'status': 'RESOURCE_EXHAUSTED', 'details': [{'@type': 'type.googleapis.com/google.rpc.Help', 'links': [{'description': 'Learn more about Gemini API quotas', 'url': 'https://aistudio.google.com/docs/rate-limits'}]}, {'@type': 'type.googleapis.com/google.rpc.QuotaFailure', 'violations': [{'description': 'Generate content requests per day limit exceeded on Free Tier. See https://aistudio.google.com/docs/rate-limits.', 'quotaMetric': 'generativelanguage.googleapis.com/generate_content_free_tier_requests', 'quotaId': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier', 'quotaDimensions': {'model': 'gemini-3.6-flash', 'location': 'global'}, 'quotaValue': '20'}]}, {'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '55221s'}]}}; failed_tests=['evaluation.agent.tasks.rq.validators.test_serializer_target::test_is_safe_serializer_classification']
- **`rq-serializer-001` (r1, `repomind`)**: `agent_error, test_failure` — error=ClientError: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. \n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 20, model: gemini-3.6-flash, description: Generate content requests per day limit exceeded on Free Tier. See https://aistudio.google.com/docs/rate-limits.\nPlease retry in 15h20m3.292557484s.', 'status': 'RESOURCE_EXHAUSTED', 'details': [{'@type': 'type.googleapis.com/google.rpc.Help', 'links': [{'description': 'Learn more about Gemini API quotas', 'url': 'https://aistudio.google.com/docs/rate-limits'}]}, {'@type': 'type.googleapis.com/google.rpc.QuotaFailure', 'violations': [{'description': 'Generate content requests per day limit exceeded on Free Tier. See https://aistudio.google.com/docs/rate-limits.', 'quotaMetric': 'generativelanguage.googleapis.com/generate_content_free_tier_requests', 'quotaId': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier', 'quotaDimensions': {'location': 'global', 'model': 'gemini-3.6-flash'}, 'quotaValue': '20'}]}, {'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '55203s'}]}}; failed_tests=['evaluation.agent.tasks.rq.validators.test_serializer_target::test_is_safe_serializer_classification']
