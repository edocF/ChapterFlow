"""Reusable factory and runner for isolated per-stage authoring agents."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import httpx
import openai
from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ModelRequest,
    ModelResponse,
    ToolErrorMiddleware,
)
from langchain.agents.middleware.types import ExtendedModelResponse, ToolCallRequest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import var_child_runnable_config
from langchain_core.tools import BaseTool
from langchain_core.tools.base import ArgsSchema
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from pydantic import BaseModel, Field, PrivateAttr

from chapterflow.agent.middleware import (
    InspectImageMiddleware,
    InvalidToolCallMiddleware,
    ProgressMiddleware,
    SandboxMiddleware,
    ToolFoldingMiddleware,
    WebResultMiddleware,
)
from chapterflow.agent.middleware.model_context import _with_metadata
from chapterflow.agent.state import ChapterFlowAgentState, RunContext
from chapterflow.agent.tools.inspect_image import InspectImageTool, current_turn
from chapterflow.authoring.artifacts import _is_linked
from chapterflow.config.schema import ToolFoldingConfig
from chapterflow.errors import UserFacingError
from chapterflow.providers.chat_model import is_deepseek_endpoint
from chapterflow.runtime.events import EventKind, ProgressCallback
from chapterflow.sandbox.manager import SandboxManager
from chapterflow.tracing import build_run_config

MAX_LOCAL_RENDER_BYTES = 5_000_000
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


class _UnconfiguredStageModel(BaseChatModel):
    """Allows graph compilation when chat_model=None; fails clearly if invoked."""

    @property
    def _llm_type(self) -> str:
        return "unconfigured-stage"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        raise RuntimeError("No chat model is configured for this stage agent")

    def bind_tools(self, tools, **kwargs):
        return self


def _tool_error_message(error: Exception, request: ToolCallRequest) -> str:
    return f"Error executing {request.tool_call['name']}: {error}"


class InspectLocalRenderInput(BaseModel):
    path: str = Field(
        min_length=1,
        description="Path to a rendered PNG screenshot under this chapter's renders/ directory.",
    )


class InspectLocalRenderTool(BaseTool):
    """Read-only tool for inspecting local Playwright PNG screenshots under a chapter's renders/ root."""

    name: str = "inspect_render_image"
    description: str = (
        "Inspect a rendered PNG screenshot under the chapter's renders/ directory "
        "(such as light_png, dark_png, chapter_light.png, or chapter_dark.png)."
    )
    args_schema: ArgsSchema | None = InspectLocalRenderInput
    _renders_root: Path = PrivateAttr()

    def __init__(self, *, renders_root: Path) -> None:
        super().__init__()
        self._renders_root = Path(renders_root)

    def _read_validated_png(self, raw_path: str) -> tuple[Path, bytes]:
        if not raw_path or not raw_path.strip() or "\x00" in raw_path:
            raise ValueError("Invalid screenshot path")
        if self._renders_root.exists() and _is_linked(self._renders_root):
            raise ValueError("Linked renders directory is not allowed")

        root = self._renders_root.resolve()
        candidate = Path(raw_path.strip())
        target = candidate if candidate.is_absolute() else (root / candidate)
        if target.exists() and _is_linked(target):
            raise ValueError("Linked screenshot file is not allowed")

        resolved = target.resolve()
        if resolved == root or not resolved.is_relative_to(root):
            raise ValueError("Screenshot path must reside under the chapter renders/ directory")

        cur = root
        for part in resolved.relative_to(root).parts:
            cur = cur / part
            if cur.exists() and _is_linked(cur):
                raise ValueError("Linked files or directories are not allowed under renders/")

        if not resolved.is_file():
            raise ValueError(f"Screenshot file does not exist: {raw_path}")
        if resolved.stat().st_size > MAX_LOCAL_RENDER_BYTES:
            raise ValueError("Screenshot exceeds size limit")

        data = resolved.read_bytes()
        if len(data) > MAX_LOCAL_RENDER_BYTES:
            raise ValueError("Screenshot exceeds size limit")
        if not data.startswith(_PNG_MAGIC):
            raise ValueError("Screenshot is not a valid PNG file")
        return resolved, data

    def _run(self, **kwargs: Any) -> str:
        raise NotImplementedError("Use inspect_render_image through ainvoke")

    async def _arun(self, path: str, *, config: RunnableConfig | None = None) -> str:
        try:
            resolved, data = await asyncio.to_thread(self._read_validated_png, path)
            return json.dumps(
                {"path": str(resolved), "status": "pending", "bytes": len(data)},
                ensure_ascii=False,
            )
        except Exception as exc:
            return json.dumps(
                {"path": path, "status": "unavailable", "reason": str(exc)},
                ensure_ascii=False,
            )

    async def model_messages(
        self,
        messages: Sequence[BaseMessage],
    ) -> tuple[list[BaseMessage], bool, list[ToolMessage]]:
        """Expand trailing inspect_render_image receipts into multimodal image_url blocks."""
        recent: list[int] = []
        for index in range(len(messages) - 1, -1, -1):
            message = messages[index]
            if not isinstance(message, ToolMessage):
                break
            if message.name == self.name and isinstance(message.content, str):
                recent.append(index)
        if not recent:
            return list(messages), False, []

        receipts: list[ToolMessage] = []
        prepared = list(messages)
        has_images = False
        for index in reversed(recent):
            receipt = messages[index]
            assert isinstance(receipt, ToolMessage)
            try:
                payload = json.loads(str(receipt.content))
            except ValueError:
                continue
            if not isinstance(payload, dict) or payload.get("status") != "pending":
                continue

            raw_path = str(payload.get("path") or "")
            try:
                resolved, data = await asyncio.to_thread(self._read_validated_png, raw_path)
                data_uri = f"data:image/png;base64,{base64.b64encode(data).decode('ascii')}"
                updated = {"path": str(resolved), "status": "viewable", "bytes": len(data)}
                text = json.dumps(updated, ensure_ascii=False)
                receipts.append(receipt.model_copy(update={"content": text}))
                prepared[index] = receipt.model_copy(
                    update={
                        "content": [
                            {"type": "text", "text": text},
                            {"type": "text", "text": f"Render screenshot: {resolved.name}"},
                            {"type": "image_url", "image_url": {"url": data_uri, "detail": "high"}},
                        ]
                    }
                )
                has_images = True
            except Exception as exc:
                failed = {"path": raw_path, "status": "unavailable", "reason": str(exc)}
                text = json.dumps(failed, ensure_ascii=False)
                receipts.append(receipt.model_copy(update={"content": text}))
                prepared[index] = receipt.model_copy(update={"content": text})

        return prepared, has_images, receipts

    @staticmethod
    def mark_delivery_failed(receipts: Sequence[ToolMessage]) -> None:
        for receipt in receipts:
            try:
                payload = json.loads(str(receipt.content))
            except ValueError:
                continue
            if isinstance(payload, dict) and payload.get("status") == "viewable":
                payload.update(
                    status="unavailable",
                    reason="Image preview could not be sent to the model.",
                )
                receipt.content = json.dumps(payload, ensure_ascii=False)


class LocalRenderImageMiddleware(AgentMiddleware[ChapterFlowAgentState, RunContext]):
    """Inject local PNG screenshot image_url blocks for the current turn with DeepSeek/error fallback."""

    def __init__(self, local_render_tool: InspectLocalRenderTool | None) -> None:
        super().__init__()
        self.local_render_tool = local_render_tool

    async def awrap_model_call(
        self,
        request: ModelRequest[RunContext],
        handler: Callable[[ModelRequest[RunContext]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | AIMessage | ExtendedModelResponse[Any]:
        if self.local_render_tool is None:
            return await handler(request)

        scan_messages = list(request.messages)
        prepared, has_images, receipts = await self.local_render_tool.model_messages(scan_messages)

        model_settings = dict(request.model_settings)
        api_base = getattr(request.model, "openai_api_base", None)
        vision_turn = has_images or any(
            isinstance(message, ToolMessage) and message.name == self.local_render_tool.name
            for message in current_turn(scan_messages)
        )
        if has_images and is_deepseek_endpoint(api_base):
            model_settings["extra_body"] = {"thinking": {"type": "disabled"}}

        response: Any = None
        token = _with_metadata({"chapterflow_vision_turn": True}) if vision_turn else None
        try:
            try:
                response = await handler(
                    request.override(messages=cast(Any, prepared), model_settings=model_settings)
                )
                failed_status = (
                    isinstance(response, ModelResponse)
                    and bool(response.result)
                    and isinstance(response.result[-1], AIMessage)
                    and response.result[-1].response_metadata.get("finish_reason") == "error"
                )
            except (openai.APIError, httpx.HTTPError, ValueError):
                if not has_images:
                    raise
                failed_status = True

            if failed_status:
                if not has_images:
                    raise UserFacingError(
                        "Model request failed; inspect the model configuration and tracing"
                    )
                InspectLocalRenderTool.mark_delivery_failed(receipts)
                replacements: dict[str, ToolMessage] = {r.id: r for r in receipts if r.id}
                fallback = [
                    replacements[m.id] if m.id is not None and m.id in replacements else m
                    for m in scan_messages
                ]
                try:
                    response = await handler(request.override(messages=cast(Any, fallback)))
                except Exception as exc:
                    raise UserFacingError(
                        "Model request failed; inspect the model configuration and tracing"
                    ) from exc
                if (
                    isinstance(response, ModelResponse)
                    and bool(response.result)
                    and isinstance(response.result[-1], AIMessage)
                    and response.result[-1].response_metadata.get("finish_reason") == "error"
                ):
                    raise UserFacingError(
                        "Model request failed; inspect the model configuration and tracing"
                    )
        finally:
            if token is not None:
                var_child_runnable_config.reset(token)

        if not receipts:
            return response
        return ExtendedModelResponse(
            model_response=response,
            command=Command(update={"messages": receipts}),
        )


@dataclass(frozen=True)
class StageAgentSpec:
    """Declarative specification for a single authoring stage agent."""

    stage: str
    actor: str
    system_prompt: str
    tools: Sequence[BaseTool]
    max_iterations: int = 12
    use_sandbox: bool = False
    use_web_results: bool = False
    use_inspect_image: bool = False
    use_local_render_image: bool = False
    use_tool_folding: bool = False
    response_format: type[BaseModel] | None = None
    model_override: str | None = None


def build_stage_agent(
    spec: StageAgentSpec,
    *,
    chat_model: BaseChatModel | None,
    sandbox: SandboxManager | None = None,
    tool_folding: ToolFoldingConfig | None = None,
    inspect_tool: InspectImageTool | None = None,
    local_render_tool: InspectLocalRenderTool | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    """Build a compiled LangChain create_agent graph for an authoring stage."""
    if spec.max_iterations < 1:
        raise ValueError("max_iterations must be at least 1")
    if spec.use_sandbox and sandbox is None:
        raise ValueError("use_sandbox=True requires a sandbox manager")
    if spec.use_web_results and sandbox is None:
        raise ValueError("use_web_results=True requires a sandbox manager")
    if spec.use_local_render_image and local_render_tool is None:
        raise ValueError("use_local_render_image=True requires a local_render_tool")

    middleware: list[AgentMiddleware[Any, Any]] = [
        InvalidToolCallMiddleware(),
        ProgressMiddleware(),
        ModelCallLimitMiddleware(run_limit=spec.max_iterations, exit_behavior="end"),
    ]
    if spec.use_web_results:
        assert sandbox is not None
        middleware.append(WebResultMiddleware(sandbox))
    if spec.use_tool_folding:
        middleware.append(
            ToolFoldingMiddleware(tool_folding or ToolFoldingConfig(), enabled=True)
        )
    if spec.use_inspect_image:
        middleware.append(InspectImageMiddleware(inspect_tool))
    if spec.use_local_render_image:
        middleware.append(LocalRenderImageMiddleware(local_render_tool))
    if spec.use_sandbox:
        assert sandbox is not None
        middleware.append(SandboxMiddleware(sandbox))
    middleware.append(ToolErrorMiddleware(on_error=_tool_error_message))

    return create_agent(
        model=chat_model if chat_model is not None else _UnconfiguredStageModel(),
        tools=list(spec.tools),
        system_prompt=spec.system_prompt,
        middleware=cast(Any, middleware),
        response_format=spec.response_format,
        state_schema=ChapterFlowAgentState,
        context_schema=RunContext,
        checkpointer=checkpointer,
    )


async def run_stage_agent(
    agent: Any,
    prompt: str,
    *,
    stage: str,
    actor: str,
    thread_id: str,
    frozen_env: str,
    on_progress: ProgressCallback | None = None,
    sandbox_binding: dict[str, Any] | None = None,
    max_iterations: int = 12,
) -> dict[str, Any]:
    """Run a stage agent with deterministic frozen_env and stage/actor-tagged events."""
    if not thread_id or len(thread_id) > 255:
        raise ValueError("thread_id must contain 1 to 255 characters")
    if max_iterations < 1:
        raise ValueError("max_iterations must be at least 1")

    tagged_progress: ProgressCallback | None = None
    if on_progress is not None:

        def _emit(kind: EventKind, **kwargs: Any) -> None:
            kwargs.setdefault("stage", stage)
            kwargs.setdefault("actor", actor)
            on_progress(kind, **kwargs)

        tagged_progress = _emit

    config: RunnableConfig = build_run_config(
        thread_id,
        tags=[f"stage:{stage}", f"actor:{actor}"],
    )
    config["configurable"] = {"thread_id": thread_id}
    config["run_name"] = f"stage:{stage}:{actor}"
    config["recursion_limit"] = max(25, max_iterations * 10 + 10)

    content = f"{frozen_env}\n\n{prompt}" if frozen_env else prompt
    inputs: dict[str, Any] = {"messages": [HumanMessage(content=content)]}
    if sandbox_binding is not None:
        inputs["sandbox"] = sandbox_binding

    if tagged_progress is not None:
        tagged_progress("stage_started")

    success = False
    try:
        result = await agent.ainvoke(
            inputs,
            config=config,
            context=RunContext(
                on_progress=tagged_progress,
                session_key=thread_id,
                user_input_enabled=False,
            ),
        )
        success = True
    finally:
        if tagged_progress is not None:
            tagged_progress("stage_finished", success=success)

    messages = result.get("messages", [])
    last = messages[-1] if messages else None
    if isinstance(last, AIMessage) and not (last.tool_calls or last.invalid_tool_calls):
        final_text = last.content if isinstance(last.content, str) else last.text
    else:
        final_text = ""

    return {
        "output_text": final_text,
        "structured_response": result.get("structured_response"),
        "messages": messages,
        "sandbox": result.get("sandbox"),
    }
