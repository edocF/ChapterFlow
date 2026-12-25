"""模型输入与工具结果投影中间件：Prompt 上下文、持久化工具折叠、网页落盘、视觉看图与坏调用修复。"""

from collections.abc import Awaitable, Callable
from typing import Any, cast

import httpx
import openai
from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse, hook_config
from langchain.agents.middleware.types import ExtendedModelResponse, ToolCallRequest
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import ensure_config, var_child_runnable_config
from langgraph.runtime import Runtime
from langgraph.types import Command

from chapterflow.agent.context import ContextBuilder
from chapterflow.agent.folding import fold_history
from chapterflow.agent.messages import invalid_tool_receipts, normalize_invalid_tool_calls
from chapterflow.agent.state import ChapterFlowAgentState, RunContext
from chapterflow.agent.tools.inspect_image import InspectImageTool, current_turn
from chapterflow.agent.web_results import WEB_RESULT_TOOLS, prepare_web_results, web_model_message
from chapterflow.config.schema import ToolFoldingConfig
from chapterflow.errors import UserFacingError
from chapterflow.providers.chat_model import is_deepseek_endpoint
from chapterflow.sandbox.manager import SandboxManager


def _with_metadata(extra: dict[str, Any]):
    base = dict(ensure_config())
    raw_meta = base.get("metadata")
    meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    base["metadata"] = {**meta, **extra}
    return var_child_runnable_config.set(cast(RunnableConfig, base))


class ContextPromptMiddleware(AgentMiddleware[ChapterFlowAgentState, RunContext]):
    """构建静态 SystemMessage（保留外层 TodoListMiddleware 附录）与冻结 turn_environment。"""

    def __init__(self, context: ContextBuilder) -> None:
        super().__init__()
        self.context = context

    async def awrap_model_call(
        self,
        request: ModelRequest[RunContext],
        handler: Callable[[ModelRequest[RunContext]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | AIMessage:
        built = self.context.build_model_messages(
            list(request.messages),
            required_output=request.state.get("required_output"),
        )
        base_system = built[0]
        history = built[1:]
        # 保留由外层内置中间件（如 TodoListMiddleware）追加到 system_message 的静态指令，并压平为纯字符串。
        extra_sys = request.system_message.text.strip() if request.system_message is not None else ""
        full_system = f"{base_system.content}\n\n{extra_sys}" if extra_sys else str(base_system.content)
        system_msg = SystemMessage(content=full_system)
        return await handler(request.override(system_message=system_msg, messages=cast(Any, history)))


class ToolFoldingMiddleware(AgentMiddleware[ChapterFlowAgentState, RunContext]):
    """基于状态持久化记录执行批量工具结果折叠，保持相邻请求的 Prompt Cache 前缀稳定。"""

    def __init__(self, policy: ToolFoldingConfig, *, enabled: bool = True) -> None:
        super().__init__()
        self.policy = policy
        self.enabled = enabled

    async def awrap_model_call(
        self,
        request: ModelRequest[RunContext],
        handler: Callable[[ModelRequest[RunContext]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | AIMessage | ExtendedModelResponse[Any]:
        if not self.enabled or not self.policy.enabled:
            return await handler(request)
        previous = list(request.state.get("folded_results", []))
        folded_messages, updated, _metrics = fold_history(list(request.messages), previous, self.policy)
        response = await handler(request.override(messages=cast(Any, folded_messages)))
        if updated == previous:
            return response
        return ExtendedModelResponse(model_response=response, command=Command(update={"folded_results": updated}))


class WebResultMiddleware(AgentMiddleware[ChapterFlowAgentState, RunContext]):
    """大模型只看网页摘要预览，超大原文落盘保存并保留于 checkpoint 消息中。"""

    def __init__(self, sandbox: SandboxManager) -> None:
        super().__init__()
        self.sandbox = sandbox

    async def awrap_model_call(
        self,
        request: ModelRequest[RunContext],
        handler: Callable[[ModelRequest[RunContext]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | AIMessage:
        projected = [web_model_message(m) for m in request.messages]
        return await handler(request.override(messages=cast(Any, projected)))

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        result = await handler(request)
        if not isinstance(result, ToolMessage) or result.name not in WEB_RESULT_TOOLS:
            return result
        runtime_cfg = dict(getattr(request.runtime, "config", None) or {})
        configurable = dict(runtime_cfg.get("configurable", {}))
        session_key = configurable.get("thread_id") or (
            request.runtime.context.session_key if request.runtime and request.runtime.context else ""
        )
        prev_binding = request.state.get("sandbox")
        configurable["thread_id"] = session_key
        configurable["sandbox"] = prev_binding
        cfg = {**runtime_cfg, "configurable": configurable}
        new_binding = await prepare_web_results([result], self.sandbox, cfg)
        if new_binding != prev_binding:
            return Command(update={"sandbox": new_binding, "messages": [result]})
        return result


class InspectImageMiddleware(AgentMiddleware[ChapterFlowAgentState, RunContext]):
    """将本轮看图结果展开为多模态消息；在 DeepSeek 上关闭 thinking 并在投递失败时回退纯文本。"""

    def __init__(self, inspect_tool: InspectImageTool | None) -> None:
        super().__init__()
        self.inspect_tool = inspect_tool

    async def awrap_model_call(
        self,
        request: ModelRequest[RunContext],
        handler: Callable[[ModelRequest[RunContext]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | AIMessage | ExtendedModelResponse[Any]:
        if self.inspect_tool is None:
            return await handler(request)

        scan_messages = list(request.messages)
        prepared, has_images, receipts = await self.inspect_tool.model_messages(scan_messages)

        model_settings = dict(request.model_settings)
        api_base = getattr(request.model, "openai_api_base", None)
        vision_turn = has_images or any(
            isinstance(message, ToolMessage) and message.name == self.inspect_tool.name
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
                InspectImageTool.mark_delivery_failed(receipts)
                replacements = {r.id: r for r in receipts if r.id}
                fallback = [replacements.get(m.id, m) for m in scan_messages]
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
        return ExtendedModelResponse(model_response=response, command=Command(update={"messages": receipts}))


class InvalidToolCallMiddleware(AgentMiddleware[ChapterFlowAgentState, RunContext]):
    """规范化坏工具调用参数；若无可执行 tool_calls 则补错误回执并跳转回 model 自愈。"""

    @hook_config(can_jump_to=["model"])
    async def aafter_model(
        self, state: ChapterFlowAgentState, runtime: Runtime[RunContext]
    ) -> dict[str, Any] | None:
        messages = state.get("messages", [])
        if not messages:
            return None
        original = messages[-1]
        if not isinstance(original, AIMessage) or not original.invalid_tool_calls:
            return None
        normalized = normalize_invalid_tool_calls(original)
        receipts = invalid_tool_receipts(normalized)
        on_progress = runtime.context.on_progress if runtime.context else None
        updates: list[BaseMessage] = []
        if normalized is not original:
            updates.append(normalized)
        updates.extend(receipts)
        if not normalized.tool_calls:
            if on_progress is not None:
                for receipt in receipts:
                    on_progress(
                        "tool_finished",
                        tool_name=receipt.name or "invalid_tool",
                        tool_call_id=receipt.tool_call_id,
                        success=False,
                        text="工具参数不完整，未执行；正在请求模型修正。",
                    )
            return {"messages": updates, "jump_to": "model"}
        # 若同时存在有效调用和无效调用，先补全无效调用的回执，后续由 ToolNode 执行有效调用。
        return {"messages": updates}
