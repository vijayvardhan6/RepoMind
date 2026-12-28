"""Shared protocol and result models for coding-agent evaluation adapters."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from evaluation.agent.orchestrator.config import AgentEvalConfig
from evaluation.agent.tasks.schema import AgentTask

AgentArm = Literal["baseline", "repomind"]
RunStatus = Literal["completed", "budget_exceeded", "timeout", "error"]


class ToolCallRecord(BaseModel):
    """Structured record of a single workspace or MCP tool invocation."""

    turn: int
    name: str
    source: Literal["workspace", "mcp"]
    arguments: dict[str, Any] = Field(default_factory=dict)
    result_summary: str = ""
    is_error: bool = False
    duration_ms: float = 0.0


class TokenUsage(BaseModel):
    """Aggregated token consumption across all model turns in a run."""

    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0

    def add(
        self,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
        total_tokens: int | None = None,
    ) -> None:
        self.input_tokens += max(int(input_tokens), 0)
        self.output_tokens += max(int(output_tokens), 0)
        self.cached_tokens += max(int(cached_tokens), 0)
        if total_tokens is not None:
            self.total_tokens += max(int(total_tokens), 0)
        else:
            self.total_tokens += max(int(input_tokens), 0) + max(int(output_tokens), 0)


class AgentRunResult(BaseModel):
    """Execution output captured from a single (task, arm) coding-agent run."""

    arm: AgentArm
    status: RunStatus = "completed"
    final_message: str = ""
    error: str | None = None
    turns: int = 0
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    tokens: TokenUsage = Field(default_factory=TokenUsage)
    total_duration_ms: float = 0.0
    llm_duration_ms: float = 0.0
    tool_duration_ms: float = 0.0
    mcp_tools_exposed: list[str] = Field(default_factory=list)
    mcp_memory_ids_returned: list[str] = Field(default_factory=list)
    transcript: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def mcp_call_count(self) -> int:
        return sum(1 for tc in self.tool_calls if tc.source == "mcp")

    @property
    def workspace_call_count(self) -> int:
        return sum(1 for tc in self.tool_calls if tc.source == "workspace")


class AgentAdapter(Protocol):
    """Interface implemented by coding-agent backends."""

    async def run_task(
        self,
        *,
        task: AgentTask,
        arm: AgentArm,
        workspace_path: Path,
        config: AgentEvalConfig,
    ) -> AgentRunResult:
        """Execute ``task`` inside ``workspace_path`` for the given ``arm``."""
        ...
