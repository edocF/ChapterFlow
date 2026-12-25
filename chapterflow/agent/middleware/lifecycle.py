"""生命周期与工具控制中间件：进度事件、沙箱懒准备、ask_user 中断、子代理回收与整书验收。"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, cast

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse, hook_config
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.prebuilt.tool_node import ToolRuntime
from langgraph.runtime import Runtime
from langgraph.types import Command
from pydantic import ValidationError

from chapterflow.agent.messages import invalid_tool_receipts, normalize_invalid_tool_calls
from chapterflow.agent.state import ChapterFlowAgentState, RunContext
from chapterflow.agent.subagent import SubagentGroup, SubagentRunner
from chapterflow.agent.tools.ask_user import AnswerInput, AskUserTool
from chapterflow.agent.tools.todos import extract_todos_from_tool_call
from chapterflow.agent.user_input import answer_hash, canonical
from chapterflow.livingbook.completion import BookCompletion
from chapterflow.sandbox.manager import SandboxManager

SANDBOX_TOOLS = {"exec", "read_file", "write_file", "edit_file", "list_dir", "spawn_subagent", "publish_book"}


def _session_key(runtime: Runtime[RunContext] | ToolRuntime[Any, Any] | None) -> str:
    if runtime is not None:
        if runtime.context and getattr(runtime.context, "session_key", ""):
            return str(runtime.context.session_key)
        cfg = getattr(runtime, "config", None) or {}
        if thread_id := cfg.get("configurable", {}).get("thread_id"):
            return str(thread_id)
    return "__default__"


def _tool_detail(name: str, args: Any) -> str:
    if not isinstance(args, Mapping):
        return ""
    if name in {"read_file", "write_file", "edit_file", "list_dir"}:
        raw = args.get("path", "")
        return raw[:500] if isinstance(raw, str) else ""
    if name == "publish_book":
        raw = args.get("summary", "")
        return raw[:160] if isinstance(raw, str) else ""
    return ""


def _extract_tool_message(result: ToolMessage | Command[Any]) -> ToolMessage | None:
    if isinstance(result, ToolMessage):
        return result
    if isinstance(result, Command) and isinstance(result.update, Mapping):
        for msg in result.update.get("messages", []):
            if isinstance(msg, ToolMessage):
                return msg
    return None


class ProgressMiddleware(AgentMiddleware[ChapterFlowAgentState, RunContext]):
    """将模型请求、工具起止、思考消息与 write_todos 更新投影到 on_progress 事件流。"""

    async def awrap_model_call(
        self,
        request: ModelRequest[RunContext],
        handler: Callable[[ModelRequest[RunContext]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | AIMessage:
        on_progress = request.runtime.context.on_progress if request.runtime and request.runtime.context else None
        if on_progress is not None:
            on_progress("model_started")
        return await handler(request)

    async def aafter_model(
        self, state: ChapterFlowAgentState, runtime: Runtime[RunContext]
    ) -> dict[str, Any] | None:
        on_progress = runtime.context.on_progress if runtime and runtime.context else None
        if on_progress is None:
            return None
        messages = state.get("messages", [])
        if not messages:
            return None
        last = messages[-1]
        if (
            isinstance(last, AIMessage)
            and (last.tool_calls or last.invalid_tool_calls)
            and isinstance(last.content, str)
            and last.content
        ):
            on_progress("message", text=last.content)
        return None

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        on_progress = (
            request.runtime.context.on_progress
            if request.runtime and request.runtime.context
            else None
        )
        name = request.tool_call["name"]
        call_id = request.tool_call["id"]
        args = request.tool_call.get("args", {})
        detail = _tool_detail(name, args)

        if request.runtime is not None and isinstance(getattr(request.runtime, "config", None), dict):
            configurable = request.runtime.config.setdefault("configurable", {})
            if on_progress is not None:
                configurable["on_progress"] = on_progress

        if on_progress is not None:
            on_progress("tool_started", tool_name=name, tool_call_id=call_id, detail=detail)

        # GraphInterrupt（如 ask_user 暂停）属于 BaseException，这里不拦截也不误报 tool_finished。
        result = await handler(request)

        tool_msg = _extract_tool_message(result)
        content = str(tool_msg.content) if tool_msg is not None else ""
        success = tool_msg is not None and tool_msg.status != "error" and not content.lstrip().startswith("Error")

        if on_progress is not None:
            if name in {"write_todos", "todo_write"} and success:
                todos = None
                if isinstance(result, Command) and isinstance(result.update, Mapping):
                    todos = result.update.get("todos")
                if todos is None:
                    todos = extract_todos_from_tool_call(args)
                if todos is not None:
                    on_progress("todo/write", todos=todos, tool_call_id=call_id)
            on_progress(
                "tool_finished",
                tool_name=name,
                tool_call_id=call_id,
                detail=detail,
                success=success,
                text="" if success else "工具返回错误，等待 Agent 处理。",
            )
        return result


class SandboxMiddleware(AgentMiddleware[ChapterFlowAgentState, RunContext]):
    """在首次调用沙箱工具时按会话懒准备沙箱，并向工具注入当前 binding 与 on_progress。"""

    def __init__(self, sandbox: SandboxManager) -> None:
        super().__init__()
        self.sandbox = sandbox
        self._locks: dict[str, asyncio.Lock] = {}
        self._bindings: dict[str, dict[str, Any]] = {}

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        name = request.tool_call["name"]
        binding = request.state.get("sandbox")
        prepared_new = False

        cfg = getattr(request.runtime, "config", None) if request.runtime else None
        configurable = cfg.setdefault("configurable", {}) if isinstance(cfg, dict) else {}
        key = configurable.get("thread_id") or _session_key(request.runtime)
        on_progress = request.runtime.context.on_progress if request.runtime and request.runtime.context else None

        if name in SANDBOX_TOOLS:
            if not key or key == "__default__":
                raise ValueError("Sandbox tools require a session thread_id")
            lock = self._locks.setdefault(key, asyncio.Lock())
            async with lock:
                current = binding if self.sandbox.is_prepared(binding) else self._bindings.get(key)
                if not self.sandbox.is_prepared(current):
                    if on_progress is not None:
                        on_progress("sandbox_preparing")
                    current = await self.sandbox.prepare(key, binding)
                    self._bindings[key] = current
                    prepared_new = True
                binding = current

        if isinstance(cfg, dict):
            configurable["sandbox"] = binding
            if on_progress is not None:
                configurable["on_progress"] = on_progress
            if key and key != "__default__":
                configurable.setdefault("thread_id", key)

        result = await handler(request)
        if not prepared_new:
            return result
        if isinstance(result, Command):
            update = dict(result.update) if isinstance(result.update, Mapping) else {}
            update["sandbox"] = binding
            return Command(update=update)
        return Command(update={"sandbox": binding, "messages": [result]})


class SubagentMiddleware(AgentMiddleware[ChapterFlowAgentState, RunContext]):
    """管理每轮只读子代理群组，阻止模型在未领取结果前结束，并在退出时保证取消回收。"""

    def __init__(self, runner_factory: Callable[[], SubagentRunner]) -> None:
        super().__init__()
        self.runner_factory = runner_factory
        self._groups: dict[str, tuple[SubagentGroup, bool]] = {}

    def active_group(
        self, runtime: Runtime[RunContext] | ToolRuntime[Any, Any] | None
    ) -> SubagentGroup | None:
        if runtime is not None and runtime.context and getattr(runtime.context, "subagents", None) is not None:
            return runtime.context.subagents
        entry = self._groups.get(_session_key(runtime))
        return entry[0] if entry is not None else None

    async def abefore_agent(
        self, state: ChapterFlowAgentState, runtime: Runtime[RunContext]
    ) -> dict[str, Any] | None:
        key = _session_key(runtime)
        if runtime.context and runtime.context.subagents is not None:
            self._groups[key] = (runtime.context.subagents, False)
            return None
        on_progress = runtime.context.on_progress if runtime.context else None
        group = SubagentGroup(self.runner_factory(), on_progress=on_progress)
        self._groups[key] = (group, True)
        return None

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        group = self.active_group(request.runtime)
        if group is not None and request.runtime is not None and isinstance(getattr(request.runtime, "config", None), dict):
            configurable = request.runtime.config.setdefault("configurable", {})
            configurable["subagents"] = group
        return await handler(request)

    @hook_config(can_jump_to=["tools"])
    async def aafter_model(
        self, state: ChapterFlowAgentState, runtime: Runtime[RunContext]
    ) -> dict[str, Any] | None:
        group = self.active_group(runtime)
        if group is None or not group.uncollected_ids:
            return None
        messages = state.get("messages", [])
        if not messages:
            return None
        last = messages[-1]
        if not isinstance(last, AIMessage) or last.tool_calls or last.invalid_tool_calls:
            return None
        # 模型打算提前结束时自动注入 wait_subagent 调用，收集全部后台子任务后再继续汇总。
        patched = last.model_copy(
            update={
                "content": "Collecting background sub-agent results before the final answer.",
                "tool_calls": [
                    {
                        "name": "wait_subagent",
                        "args": {"task_id": task_id},
                        "id": uuid.uuid4().hex,
                        "type": "tool_call",
                    }
                    for task_id in group.uncollected_ids
                ],
            }
        )
        return {"messages": [patched], "jump_to": "tools"}

    async def aafter_agent(
        self, state: ChapterFlowAgentState, runtime: Runtime[RunContext]
    ) -> dict[str, Any] | None:
        entry = self._groups.pop(_session_key(runtime), None)
        if entry is not None:
            group, owned = entry
            if owned:
                await group.close()
        return None


class AskUserMiddleware(AgentMiddleware[ChapterFlowAgentState, RunContext]):
    """控制 ask_user 工具可见性、并发安全校验与 LangGraph interrupt 挂起/恢复。"""

    def __init__(
        self,
        user_input: Any = None,
        *,
        subagent_middleware: SubagentMiddleware | None = None,
    ) -> None:
        super().__init__()
        self.user_input = user_input
        self.subagent_middleware = subagent_middleware

    def _is_enabled(self, runtime: Runtime[RunContext] | ToolRuntime[Any, Any] | None) -> bool:
        if self.user_input is None:
            return False
        key = _session_key(runtime)
        if (
            key == "__default__"
            and runtime is not None
            and runtime.context is not None
            and getattr(runtime.context, "user_input_enabled", False)
        ):
            return True
        return bool(self.user_input.enabled_for(key))

    async def awrap_model_call(
        self,
        request: ModelRequest[RunContext],
        handler: Callable[[ModelRequest[RunContext]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | AIMessage:
        if self._is_enabled(request.runtime):
            return await handler(request)
        filtered = [t for t in request.tools if getattr(t, "name", None) != "ask_user"]
        return await handler(request.override(tools=filtered))

    @hook_config(can_jump_to=["model"])
    async def aafter_model(
        self, state: ChapterFlowAgentState, runtime: Runtime[RunContext]
    ) -> dict[str, Any] | None:
        messages = state.get("messages", [])
        if not messages:
            return None
        original = messages[-1]
        if not isinstance(original, AIMessage):
            return None
        if not any(call["name"] == "ask_user" for call in original.tool_calls):
            return None

        message = normalize_invalid_tool_calls(original)
        prefix: list[BaseMessage] = [message] if message is not original else []
        calls = message.tool_calls
        invalid = invalid_tool_receipts(message)
        group = self.subagent_middleware.active_group(runtime) if self.subagent_middleware else (
            runtime.context.subagents if runtime and runtime.context else None
        )

        reason = None
        if not self._is_enabled(runtime):
            reason = "ask_user is unavailable in this environment."
        elif len(calls) != 1 or invalid:
            reason = "ask_user MUST be the only call. No calls in this batch were executed."
        elif group is not None and group.uncollected_ids:
            reason = "Collect ALL subagent results with wait_subagent before asking the user."

        if reason is None:
            return None

        rejections = [
            ToolMessage(content=f"Error: {reason}", name=call["name"], tool_call_id=call["id"])
            for call in calls
        ]
        return {"messages": [*prefix, *rejections, *invalid], "jump_to": "model"}

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        if request.tool_call["name"] != "ask_user":
            return await handler(request)
        call = request.tool_call
        if not self._is_enabled(request.runtime):
            return ToolMessage(
                content="Error: ask_user is unavailable in this environment.",
                name="ask_user",
                tool_call_id=call["id"],
            )
        try:
            reply = AskUserTool.pause(call["args"], call["id"])
        except ValidationError as error:
            return ToolMessage(
                content=f"Error: invalid ask_user questions: {error}",
                name="ask_user",
                tool_call_id=call["id"],
            )
        answers = AnswerInput(answers=reply["answers"]).model_dump()["answers"]
        return ToolMessage(
            content=canonical({"answers": answers}),
            name="ask_user",
            tool_call_id=call["id"],
            additional_kwargs={
                "user_input": {
                    "request_id": reply["request_id"],
                    "status": "answered",
                    "answer_hash": answer_hash(answers),
                }
            },
        )


class BookCompletionMiddleware(AgentMiddleware[ChapterFlowAgentState, RunContext]):
    """当 required_output='book' 时在模型停下前执行书稿校验与入库，不合格则返回修复。"""

    def __init__(self, completion: BookCompletion, *, max_iterations: int) -> None:
        super().__init__()
        self.completion = completion
        self.max_iterations = max_iterations

    @hook_config(can_jump_to=["model", "end"])
    async def aafter_model(
        self, state: ChapterFlowAgentState, runtime: Runtime[RunContext]
    ) -> dict[str, Any] | None:
        if not state.get("required_output"):
            return None
        messages = state.get("messages", [])
        if not messages:
            return None
        last = messages[-1]
        if not isinstance(last, AIMessage) or last.tool_calls or last.invalid_tool_calls:
            return None

        on_progress = runtime.context.on_progress if runtime and runtime.context else None
        raw_cfg = dict(getattr(runtime, "config", None) or {})
        configurable = dict(raw_cfg.get("configurable", {}))
        configurable.setdefault("thread_id", _session_key(runtime))
        raw_cfg["configurable"] = configurable
        cfg = cast(RunnableConfig, raw_cfg)

        updates = await self.completion.finish(state, cfg, on_progress=on_progress)
        status = updates.get("completion_status")
        if status == "repair":
            candidate = last.model_copy(
                update={
                    "additional_kwargs": {
                        **last.additional_kwargs,
                        "chapterflow_internal": "completion_candidate",
                    }
                }
            )
            call_count = state.get("run_model_call_count", 0)
            if call_count >= self.max_iterations:
                return {
                    **updates,
                    "completion_status": "failed",
                    "messages": [
                        candidate,
                        *updates.get("messages", []),
                        AIMessage(content="Required output is incomplete: model-call budget exhausted."),
                    ],
                    "jump_to": "end",
                }
            return {
                **updates,
                "messages": [candidate, *updates.get("messages", [])],
                "jump_to": "model",
            }
        if status == "complete":
            if "chapterflow_internal" in last.additional_kwargs:
                metadata = dict(last.additional_kwargs)
                metadata.pop("chapterflow_internal", None)
                updates["messages"] = [last.model_copy(update={"additional_kwargs": metadata})]
            return updates
        return updates or None

    async def aafter_agent(
        self, state: ChapterFlowAgentState, runtime: Runtime[RunContext]
    ) -> dict[str, Any] | None:
        if state.get("required_output") and state.get("completion_status") != "complete":
            return {"completion_status": "failed"}
        return None
