"""Lightweight google-genai tool-calling agent adapter (no external agent framework)."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any

from evaluation.agent.adapters.base import AgentArm, AgentRunResult, TokenUsage, ToolCallRecord
from evaluation.agent.adapters.mcp_client import RepoMindMCPClient, connect_repomind_mcp
from evaluation.agent.adapters.workspace_tools import (
    WORKSPACE_TOOL_SPECS,
    ToolSpec,
    WorkspaceToolExecutor,
)
from evaluation.agent.orchestrator.config import AgentEvalConfig
from evaluation.agent.tasks.schema import AgentTask


def _summary(text: str, max_len: int = 500) -> str:
    cleaned = text.replace("\n", " ").strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[:max_len] + "..."


class GenAIAgentAdapter:
    """Runs identical Gemini tool-calling loops with or without RepoMind MCP tools."""

    def __init__(self, *, api_key: str | None = None) -> None:
        self._api_key = (
            api_key
            or os.environ.get("GOOGLE_API_KEY")
            or os.environ.get("GEMINI_API_KEY")
            or os.environ.get("REPOMIND_GOOGLE_API_KEY")
        )
        if not self._api_key:
            try:
                from repomind.core.config import get_settings

                self._api_key = get_settings().google_api_key
            except Exception:
                self._api_key = None

    async def run_task(
        self,
        *,
        task: AgentTask,
        arm: AgentArm,
        workspace_path: Path,
        config: AgentEvalConfig,
    ) -> AgentRunResult:
        if not self._api_key:
            return AgentRunResult(
                arm=arm,
                status="error",
                error="Missing API key: set GOOGLE_API_KEY or GEMINI_API_KEY.",
            )

        if arm == "repomind":
            async with connect_repomind_mcp(
                config.mcp,
                repository_id=task.repository_id,
            ) as mcp_client:
                return await self._run_loop(
                    task=task,
                    arm=arm,
                    workspace_path=workspace_path,
                    config=config,
                    mcp_client=mcp_client,
                )

        return await self._run_loop(
            task=task,
            arm=arm,
            workspace_path=workspace_path,
            config=config,
            mcp_client=None,
        )

    async def _run_loop(
        self,
        *,
        task: AgentTask,
        arm: AgentArm,
        workspace_path: Path,
        config: AgentEvalConfig,
        mcp_client: RepoMindMCPClient | None,
    ) -> AgentRunResult:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=self._api_key)
        workspace_exec = WorkspaceToolExecutor(
            workspace_path,
            command_timeout_seconds=config.budget.command_timeout_seconds,
        )

        all_specs: list[ToolSpec] = list(WORKSPACE_TOOL_SPECS)
        mcp_tools_exposed: list[str] = []
        if mcp_client is not None:
            all_specs.extend(mcp_client.tool_specs)
            mcp_tools_exposed = [spec.name for spec in mcp_client.tool_specs]

        declarations = [
            types.FunctionDeclaration(
                name=spec.name,
                description=spec.description,
                parameters_json_schema=spec.parameters,
            )
            for spec in all_specs
        ]
        tool_config = [types.Tool(function_declarations=declarations)]

        gen_config_kwargs: dict[str, Any] = {
            "system_instruction": config.system_instructions,
            "temperature": config.temperature,
            "tools": tool_config,
        }
        if config.seed is not None:
            gen_config_kwargs["seed"] = config.seed
        gen_config = types.GenerateContentConfig(**gen_config_kwargs)

        contents: list[types.Content] = [
            types.Content(
                role="user",
                parts=[types.Part.from_text(text=task.prompt)],
            )
        ]

        tokens = TokenUsage()
        tool_calls: list[ToolCallRecord] = []
        mcp_memory_ids: list[str] = []
        transcript: list[dict[str, Any]] = [{"role": "user", "text": task.prompt}]

        run_start = time.perf_counter()
        llm_ms = 0.0
        tool_ms = 0.0
        final_message = ""
        status: Any = "completed"
        error_msg: str | None = None
        turns = 0

        try:
            for turn in range(1, config.budget.max_turns + 1):
                elapsed = time.perf_counter() - run_start
                if elapsed >= config.budget.timeout_seconds:
                    status = "timeout"
                    error_msg = f"Run exceeded timeout of {config.budget.timeout_seconds}s."
                    break

                if (
                    config.budget.max_total_tokens is not None
                    and tokens.total_tokens >= config.budget.max_total_tokens
                ):
                    status = "budget_exceeded"
                    error_msg = f"Exceeded max_total_tokens={config.budget.max_total_tokens}."
                    break

                turns = turn
                remaining = max(config.budget.timeout_seconds - elapsed, 1.0)
                llm_start = time.perf_counter()
                response = None
                for attempt in range(3):
                    try:
                        response = await asyncio.wait_for(
                            asyncio.to_thread(
                                client.models.generate_content,
                                model=config.model,
                                contents=contents,
                                config=gen_config,
                            ),
                            timeout=remaining,
                        )
                        break
                    except Exception as exc:
                        exc_text = str(exc)
                        is_retryable = "503" in exc_text or "UNAVAILABLE" in exc_text or "429" in exc_text
                        if not is_retryable or attempt == 2:
                            raise
                        await asyncio.sleep(2.0 * (attempt + 1))
                llm_ms += (time.perf_counter() - llm_start) * 1000.0

                usage = getattr(response, "usage_metadata", None)
                if usage is not None:
                    tokens.add(
                        input_tokens=getattr(usage, "prompt_token_count", 0) or 0,
                        output_tokens=getattr(usage, "candidates_token_count", 0) or 0,
                        cached_tokens=getattr(usage, "cached_content_token_count", 0) or 0,
                        total_tokens=getattr(usage, "total_token_count", None),
                    )

                candidates = getattr(response, "candidates", None) or []
                if not candidates or candidates[0].content is None:
                    status = "error"
                    error_msg = "Model returned no content candidates."
                    break

                model_content = candidates[0].content
                contents.append(model_content)

                fcalls = list(getattr(response, "function_calls", None) or [])
                text_parts = [
                    p.text for p in (model_content.parts or []) if getattr(p, "text", None)
                ]
                if text_parts:
                    final_message = "\n".join(text_parts)
                    transcript.append({"role": "model", "turn": turn, "text": final_message})

                if not fcalls:
                    status = "completed"
                    break

                response_parts: list[types.Part] = []
                for fc in fcalls:
                    if len(tool_calls) >= config.budget.max_tool_calls:
                        status = "budget_exceeded"
                        error_msg = f"Exceeded max_tool_calls={config.budget.max_tool_calls}."
                        break

                    name = str(fc.name)
                    args = dict(fc.args) if fc.args else {}
                    t_start = time.perf_counter()
                    if mcp_client is not None and name in mcp_client.tool_names:
                        source = "mcp"
                        out_text, is_error, mem_ids = await mcp_client.call_tool(name, args)
                        mcp_memory_ids.extend(mem_ids)
                    else:
                        source = "workspace"
                        out_text, is_error = await asyncio.to_thread(
                            workspace_exec.execute, name, args
                        )
                    dur_ms = round((time.perf_counter() - t_start) * 1000.0, 3)
                    tool_ms += dur_ms

                    tool_calls.append(
                        ToolCallRecord(
                            turn=turn,
                            name=name,
                            source=source,
                            arguments=args,
                            result_summary=_summary(out_text),
                            is_error=is_error,
                            duration_ms=dur_ms,
                        )
                    )
                    transcript.append(
                        {
                            "role": "tool",
                            "turn": turn,
                            "source": source,
                            "name": name,
                            "arguments": args,
                            "is_error": is_error,
                            "output": _summary(out_text, 2000),
                        }
                    )
                    response_parts.append(
                        types.Part.from_function_response(
                            name=name,
                            response={"result": out_text, "is_error": is_error},
                        )
                    )

                if status == "budget_exceeded":
                    break
                contents.append(types.Content(role="user", parts=response_parts))
            else:
                status = "budget_exceeded"
                error_msg = f"Reached max_turns={config.budget.max_turns}."
        except TimeoutError:
            status = "timeout"
            error_msg = f"Run exceeded timeout of {config.budget.timeout_seconds}s."
        except Exception as exc:
            status = "error"
            error_msg = f"{type(exc).__name__}: {exc}"

        total_ms = round((time.perf_counter() - run_start) * 1000.0, 3)
        return AgentRunResult(
            arm=arm,
            status=status,
            final_message=final_message,
            error=error_msg,
            turns=turns,
            tool_calls=tool_calls,
            tokens=tokens,
            total_duration_ms=total_ms,
            llm_duration_ms=round(llm_ms, 3),
            tool_duration_ms=round(tool_ms, 3),
            mcp_tools_exposed=mcp_tools_exposed,
            mcp_memory_ids_returned=list(dict.fromkeys(mcp_memory_ids)),
            transcript=transcript,
        )
