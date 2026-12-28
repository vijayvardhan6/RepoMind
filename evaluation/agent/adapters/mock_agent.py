"""Deterministic mock agent adapter for offline testing and dry runs."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from evaluation.agent.adapters.base import AgentArm, AgentRunResult, TokenUsage, ToolCallRecord
from evaluation.agent.orchestrator.config import AgentEvalConfig
from evaluation.agent.tasks.schema import AgentTask

MockHandler = Callable[[AgentTask, AgentArm, Path], AgentRunResult]


class MockAgentAdapter:
    """Offline deterministic adapter for unit tests and orchestrator verification."""

    def __init__(self, handler: MockHandler | None = None) -> None:
        self._handler = handler

    async def run_task(
        self,
        *,
        task: AgentTask,
        arm: AgentArm,
        workspace_path: Path,
        config: AgentEvalConfig,
    ) -> AgentRunResult:
        if self._handler is not None:
            return self._handler(task, arm, workspace_path)

        return AgentRunResult(
            arm=arm,
            status="completed",
            final_message=f"Mock {arm} run completed without changes for {task.id}.",
            turns=1,
            tool_calls=[
                ToolCallRecord(
                    turn=1,
                    name="list_files",
                    source="workspace",
                    arguments={"subdir": "."},
                    result_summary="[]",
                    duration_ms=1.0,
                )
            ],
            tokens=TokenUsage(input_tokens=100, output_tokens=20, total_tokens=120),
            total_duration_ms=5.0,
            llm_duration_ms=4.0,
            tool_duration_ms=1.0,
            mcp_tools_exposed=(
                ["search_memories", "get_memory", "get_related_memories", "report_memory_feedback"]
                if arm == "repomind"
                else []
            ),
            transcript=[
                {"role": "user", "text": task.prompt},
                {"role": "model", "turn": 1, "text": f"Mock {arm} response."},
            ],
        )
