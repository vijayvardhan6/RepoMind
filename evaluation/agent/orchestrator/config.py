"""YAML configuration loader for coding-agent effectiveness evaluations."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class ModelPricing(BaseModel):
    """Estimated USD cost per 1M tokens for reporting cost trade-offs."""

    model_config = ConfigDict(extra="forbid")

    input_per_million_usd: float = Field(default=0.0, ge=0.0)
    output_per_million_usd: float = Field(default=0.0, ge=0.0)
    cached_input_per_million_usd: float = Field(default=0.0, ge=0.0)


class BudgetConfig(BaseModel):
    """Identical execution budget applied to both Baseline and RepoMind arms."""

    model_config = ConfigDict(extra="forbid")

    max_turns: int = Field(default=20, ge=1, le=200)
    max_tool_calls: int = Field(default=40, ge=1, le=500)
    max_total_tokens: int | None = Field(default=None, ge=1)
    timeout_seconds: float = Field(default=300.0, gt=0.0, le=3600.0)
    command_timeout_seconds: float = Field(default=60.0, gt=0.0, le=600.0)


class MCPServerConfig(BaseModel):
    """Configuration for launching the RepoMind MCP server in the RepoMind arm."""

    model_config = ConfigDict(extra="forbid")

    command: str = Field(default="python", min_length=1)
    args: list[str] = Field(default_factory=lambda: ["-m", "repomind.mcp", "--transport", "stdio"])
    env: dict[str, str] = Field(default_factory=dict)
    pin_repository_id: bool = True
    startup_timeout_seconds: float = Field(default=30.0, gt=0.0, le=120.0)


class JudgeConfig(BaseModel):
    """Optional LLM-as-judge configuration for supplementary subjective evaluation."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    model: str = "gemini-2.5-flash"
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    timeout_seconds: float = Field(default=60.0, gt=0.0, le=300.0)


class AgentEvalConfig(BaseModel):
    """Top-level reproducible configuration for coding-agent evaluation runs."""

    model_config = ConfigDict(extra="forbid")

    adapter: Literal["genai", "mock"] = "genai"
    model: str = Field(default="gemini-2.5-pro", min_length=1)
    model_version: str = Field(default="gemini-2.5-pro", min_length=1)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    seed: int | None = 42
    system_instructions: str = (
        "You are an expert software engineer. Solve the assigned engineering task "
        "in the repository workspace with minimal, clean, well-tested changes. "
        "Inspect existing code and conventions before editing. Do not modify test "
        "files unless the task explicitly asks you to. When finished, summarize "
        "your changes and stop calling tools."
    )
    default_repo_path: str | None = None
    tasks_path: str = "evaluation/agent/tasks"
    results_dir: str = "evaluation/agent/results"
    arm_order: Literal["baseline-first", "repomind-first", "alternating"] = "alternating"
    repeats: int = Field(default=1, ge=1, le=20)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    mcp: MCPServerConfig = Field(default_factory=MCPServerConfig)
    judge: JudgeConfig = Field(default_factory=JudgeConfig)
    pricing: dict[str, ModelPricing] = Field(default_factory=dict)

    def config_hash(self) -> str:
        """Deterministic SHA-256 hash of the resolved configuration."""
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def estimate_cost_usd(
        self,
        *,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int = 0,
    ) -> float | None:
        """Return estimated USD cost if pricing is configured for the active model."""
        rates = self.pricing.get(self.model) or self.pricing.get(self.model_version)
        if rates is None:
            return None
        billable_input = max(input_tokens - cached_tokens, 0)
        cost = (
            (billable_input / 1_000_000.0) * rates.input_per_million_usd
            + (cached_tokens / 1_000_000.0) * rates.cached_input_per_million_usd
            + (output_tokens / 1_000_000.0) * rates.output_per_million_usd
        )
        return round(cost, 6)


def load_agent_eval_config(config_path: Path) -> AgentEvalConfig:
    """Load and validate an AgentEvalConfig from a YAML file."""
    if not config_path.is_file():
        raise FileNotFoundError(f"Agent evaluation config file not found: {config_path}")
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"Expected a YAML mapping in {config_path}")
    return AgentEvalConfig.model_validate(raw)
