"""Optional LLM-as-judge evaluator for supplementary subjective rubric checks.

Disabled by default. Results are stored separately under ``subjective_evaluation``
and never affect deterministic task success, constraint, or regression metrics.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from pydantic import BaseModel, Field

from evaluation.agent.orchestrator.config import JudgeConfig
from evaluation.agent.tasks.schema import AgentTask


class SubjectiveRubricScore(BaseModel):
    """Per-criterion subjective score returned by the optional LLM judge."""

    criterion: str
    score: float = Field(ge=0.0, le=1.0)
    rationale: str = ""


class SubjectiveEvaluation(BaseModel):
    """Separate subjective evaluation payload attached to an arm run."""

    judge_model: str
    overall_score: float | None = Field(default=None, ge=0.0, le=1.0)
    criteria_scores: list[SubjectiveRubricScore] = Field(default_factory=list)
    summary: str = ""
    error: str | None = None


def _build_judge_prompt(task: AgentTask, patch_text: str, final_message: str) -> str:
    rubric_lines = "\n".join(f"- {item}" for item in task.judge_rubric)
    clipped_patch = patch_text[:20000]
    return (
        "You are a strict software engineering code reviewer.\n"
        "Evaluate the patch ONLY against the rubric criteria below.\n"
        "Return strict JSON with keys: overall_score (0..1), summary (string), "
        "criteria_scores (list of {criterion, score, rationale}).\n\n"
        f"TASK PROMPT:\n{task.prompt}\n\n"
        f"RUBRIC CRITERIA:\n{rubric_lines}\n\n"
        f"AGENT SUMMARY:\n{final_message}\n\n"
        f"GIT PATCH:\n```diff\n{clipped_patch}\n```\n"
    )


async def evaluate_subjective_rubric(
    *,
    task: AgentTask,
    patch_text: str,
    final_message: str,
    judge_config: JudgeConfig,
    api_key: str | None = None,
) -> SubjectiveEvaluation | None:
    """Run optional LLM-as-judge evaluation when enabled and task has a rubric."""
    if not judge_config.enabled or not task.judge_rubric:
        return None

    resolved_key = (
        api_key
        or os.environ.get("GOOGLE_API_KEY")
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("REPOMIND_GOOGLE_API_KEY")
    )
    if not resolved_key:
        try:
            from repomind.core.config import get_settings

            resolved_key = get_settings().google_api_key
        except Exception:
            resolved_key = None
    if not resolved_key:
        return SubjectiveEvaluation(
            judge_model=judge_config.model,
            error="Missing API key for LLM-as-judge evaluation.",
        )

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=resolved_key)
        prompt = _build_judge_prompt(task, patch_text, final_message)
        cfg = types.GenerateContentConfig(
            temperature=judge_config.temperature,
            response_mime_type="application/json",
        )
        response = await asyncio.wait_for(
            asyncio.to_thread(
                client.models.generate_content,
                model=judge_config.model,
                contents=prompt,
                config=cfg,
            ),
            timeout=judge_config.timeout_seconds,
        )
        raw_text = getattr(response, "text", "") or "{}"
        parsed: dict[str, Any] = json.loads(raw_text)
        criteria = [
            SubjectiveRubricScore.model_validate(item)
            for item in (parsed.get("criteria_scores") or [])
        ]
        overall = parsed.get("overall_score")
        return SubjectiveEvaluation(
            judge_model=judge_config.model,
            overall_score=float(overall) if isinstance(overall, (int, float)) else None,
            criteria_scores=criteria,
            summary=str(parsed.get("summary") or ""),
        )
    except Exception as exc:
        return SubjectiveEvaluation(
            judge_model=judge_config.model,
            error=f"{type(exc).__name__}: {exc}",
        )
