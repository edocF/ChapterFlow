"""Agent 执行图：agent → tools → agent；无工具调用时结束，达到上限时先补取消回执。"""

import asyncio
import copy
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.runtime import Runtime as GraphRuntime
from pydantic import ValidationError

from chapterflow.agent.context import ContextBuilder
from chapterflow.agent.folding import ReadFoldedResult, fold_history
from chapterflow.agent.graph import (
    AgentState,
    build_agent_graph,
    execute_tool_calls,
    finish_model_limit,
    invalid_tool_receipts,
    normalize_invalid_tool_calls,
    route_after_model,
)
from chapterflow.agent.graph import cancel_tool_call as cancel_tool_call
from chapterflow.agent.subagent import SubagentGroup, SubagentRunner
from chapterflow.agent.tools.ask_user import (
    AnswerInput,
    AskUserTool,
    UserInputError,
    UserInputRequired,
)
from chapterflow.agent.tools.filesystem import (
    EditFileTool,
    ListDirTool,
    ReadFileTool,
    WriteFileTool,
)
from chapterflow.agent.tools.image_search import ImageSearchTool
from chapterflow.agent.tools.inspect_image import InspectImageTool, current_turn
from chapterflow.agent.tools.registry import ToolRegistry
from chapterflow.agent.tools.search import WebSearchTool
from chapterflow.agent.tools.shell import ExecTool
from chapterflow.agent.tools.subagent import SpawnSubagentTool, WaitSubagentTool
from chapterflow.agent.tools.todos import TodoWriteTool, due_reminder, latest_plan
from chapterflow.agent.tools.web import WebFetchTool
from chapterflow.agent.user_input import UserInput, answer_hash, canonical
from chapterflow.agent.web_results import prepare_web_results, web_model_message
from chapterflow.config.schema import SandboxConfig, TodoConfig, ToolFoldingConfig, ToolsConfig
from chapterflow.errors import UserFacingError, UserFacingValueError
from chapterflow.providers.base import LLMProvider
from chapterflow.runtime.events import ProgressCallback
from chapterflow.sandbox.manager import SandboxManager
from chapterflow.session.lock import SessionGuard
from chapterflow.tracing import build_run_config

NO_RESPONSE = "I've completed processing but have no response to give."
SANDBOX_TOOLS = {"exec", "read_file", "write_file", "edit_file", "list_dir", "spawn_subagent", "deep_search", "publish_book"}


@dataclass(frozen=True)
class RunContext:
    """本次图执行的临时依赖；与下方写入 checkpoint 的 AgentState 分开。"""

    on_progress: ProgressCallback | None = None
    tools: ToolRegistry | None = None
    subagents: SubagentGroup | None = None


class AgentLoop:
    """调度模型与工具。数据库连接由 CLI 管理，并以 checkpointer 注入。"""

    def __init__(
        self,
        provider: LLMProvider | None,
        workspace: Path,
        model: str | None = None,
        max_iterations: int = 40,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        checkpointer: BaseCheckpointSaver | None = None,
        tools_config: ToolsConfig | None = None,
        sandbox: SandboxManager | None = None,
        session_guard: SessionGuard | None = None,
        *,
        identity_prompt: str = "generic-identity",
        completion=None,
        user_input: bool = False,
        tool_folding: ToolFoldingConfig | None = None,
        todo: TodoConfig | None = None,
    ):
        self.provider = provider
        self.workspace = workspace
        self.model = model or (provider.get_default_model() if provider else None)
        self.max_iterations = max_iterations
        self.max_tokens = max_tokens
        self.temperature = temperature
        if max_iterations < 1:
            raise ValueError("max_iterations must be at least 1")
        self.checkpointer = checkpointer
        self.tools_config = tools_config or ToolsConfig()
        self.sandbox = sandbox or SandboxManager(SandboxConfig(), workspace)
        self.session_guard = session_guard or SessionGuard()
        self.completion = completion
        if user_input and checkpointer is None:
            raise ValueError("User input requires a durable checkpointer")
        self.user_input = UserInput(self) if user_input else None

        self.context = ContextBuilder(workspace, identity_prompt=identity_prompt)
        self.tools = ToolRegistry()
        self._register_default_tools()
        self.todo = todo or TodoConfig(allow_parallel_in_progress=True)
        self.tools.register(TodoWriteTool(self.todo))
        self.tool_folding = tool_folding or ToolFoldingConfig()
        if checkpointer is not None and self.tool_folding.enabled:
            self.tools.register(ReadFoldedResult(self.inspect_state))
        if self.user_input is not None:
            self.tools.register(AskUserTool())
        self.graph = self._build_graph()

    def _register_default_tools(self) -> None:
        """注册沙箱文件、命令与网页读取工具。"""
        self.tools.register(ReadFileTool(manager=self.sandbox))
        self.tools.register(WriteFileTool(manager=self.sandbox))
        self.tools.register(EditFileTool(manager=self.sandbox))
        self.tools.register(ListDirTool(manager=self.sandbox))
        shell = self.tools_config.exec
        self.tools.register(
            ExecTool(
                manager=self.sandbox,
                timeout=shell.timeout,
                max_output_chars=shell.max_output_chars,
            )
        )
        fetch = self.tools_config.web.fetch
        search = self.tools_config.web.search
        self.tools.register(
            WebFetchTool(manager=None, provider=self.provider, model=self.model, timeout=fetch.timeout, max_chars=fetch.max_chars,
                         deepseek_api_key=search.deepseek_api_key)
        )
        if search.text_provider:
            self.tools.register(WebSearchTool(settings=search))
        if search.openverse_enabled:
            self.tools.register(ImageSearchTool(settings=search, provider=self.provider, model=self.model))

    @asynccontextmanager
    async def _open_run(self, on_progress):
        """一轮独立的后台任务组和工具箱；退出前等所有子任务收尾。"""
        runner = SubagentRunner(
            self.provider,
            self.sandbox,
            self.model,
            max_tokens=min(self.max_tokens, 4096),
            temperature=self.temperature,
            search_tool=self.tools.get("web_search"),
            image_search_tool=self.tools.get("image_search"),
        )
        group = SubagentGroup(runner, on_progress=on_progress)
        tools = ToolRegistry()
        for tool in self.tools.get_definitions():
            tools.register(tool)
        tools.register(SpawnSubagentTool(group=group))
        tools.register(WaitSubagentTool(group=group))
        try:
            yield RunContext(on_progress=on_progress, tools=tools, subagents=group)
        finally:
            await group.close()

    # ------------------------------------------------------------------
    # Graph
    # ------------------------------------------------------------------

    def _build_graph(self):
        return build_agent_graph(
            agent_node=self._agent_node,
            tools_node=self._tools_node,
            should_continue=self._should_continue,
            finish_limit_node=self._finish_limit_node,
            prepare_sandbox_node=self._prepare_sandbox_node,
            completion_node=self._complete_node if self.completion is not None else None,
            ask_user_node=self._ask_user_node,
            context_schema=RunContext,
            checkpointer=self.checkpointer,
        )

    async def _agent_node(
        self,
        state: AgentState,
        config: RunnableConfig,
        runtime: GraphRuntime[RunContext],
    ) -> dict[str, Any]:
        """Commit text receipts and the reply together after a successful model call."""
        if self.provider is None:
            raise RuntimeError("No model provider is configured for this inspection-only AgentLoop")
        model_messages = self.context.build_model_messages(state["messages"], required_output=state.get("required_output"))
        on_progress = runtime.context.on_progress if runtime.context else None
        tools = (
            runtime.context.tools
            if runtime.context and runtime.context.tools is not None
            else self.tools
        )
        model_messages = [web_model_message(m) for m in model_messages]
        folded = state.get("folded_results", [])
        fold_metrics = {}
        if self.checkpointer is not None and self.tool_folding.enabled:
            model_messages, folded, fold_metrics = fold_history(model_messages, folded, self.tool_folding)
        inspect_image = tools.get("inspect_image")
        prepared, has_images, receipts = (
            await inspect_image.model_messages(model_messages)
            if isinstance(inspect_image, InspectImageTool) else (model_messages, False, [])
        )
        reminder = due_reminder(state["messages"], self.todo.reminder) if tools.has("todo_write") else None
        if reminder:
            prepared = [*prepared, reminder]
        if on_progress is not None:
            on_progress("model_started")
        # 模板编译后才能记录实际版本；不修改 LangGraph 传入的 config。
        model_config: RunnableConfig = {
            **config,
            "metadata": {**config.get("metadata", {}), **self.context.prompt_metadata(), "tool_folding": fold_metrics},
        }
        if isinstance(inspect_image, InspectImageTool) and any(
            isinstance(message, ToolMessage) and message.name == inspect_image.name
            for message in current_turn(state["messages"])
        ):
            model_config["metadata"]["chapterflow_vision_turn"] = True
        model_tools = [tool for tool in tools.get_definitions() if tool.name != "ask_user" or (
            self.user_input is not None and self.user_input.enabled_for(config.get("configurable", {}).get("thread_id", "")))]
        response = await self.provider.chat(
            messages=prepared,
            tools=model_tools,
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            config=model_config,
        )
        if has_images and response.response_metadata.get("finish_reason") == "error":
            InspectImageTool.mark_delivery_failed(receipts)
            replacements = {receipt.id: receipt for receipt in receipts}
            fallback = [replacements.get(message.id, message) for message in model_messages]
            if reminder:
                fallback.append(reminder)
            response = await self.provider.chat(messages=fallback, tools=model_tools, model=self.model,
                                                max_tokens=self.max_tokens, temperature=self.temperature, config=model_config)
        if response.response_metadata.get("finish_reason") == "error":
            raise UserFacingError(
                "Model request failed; inspect the model configuration and tracing"
            )
        response = normalize_invalid_tool_calls(response)
        group = runtime.context.subagents if runtime.context else None
        if not (response.tool_calls or response.invalid_tool_calls) and group is not None and group.uncollected_ids:
            # 模型提前结束时先领取后台结果，再让下一次模型调用总结。
            response = response.model_copy(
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
        if (
            on_progress is not None
            and (response.tool_calls or response.invalid_tool_calls)
            and isinstance(response.content, str)
            and response.content
        ):
            on_progress("message", text=response.content)
        if state.get("required_output") and not (response.tool_calls or response.invalid_tool_calls):
            response = response.model_copy(update={"additional_kwargs": {**response.additional_kwargs, "chapterflow_internal": "completion_candidate"}})
        return {"messages": [*receipts, *([reminder] if reminder else []), response], "iterations": state["iterations"] + 1,
                "folded_results": folded}

    async def _prepare_sandbox_node(
        self,
        state: AgentState,
        config: RunnableConfig,
        runtime: GraphRuntime[RunContext],
    ) -> dict[str, Any]:
        names = {call["name"] for call in cast(AIMessage, state["messages"][-1]).tool_calls}
        if not names.intersection(SANDBOX_TOOLS):
            return {}
        key = config.get("configurable", {}).get("thread_id")
        if not key:
            raise ValueError("Sandbox tools require a session thread_id")
        on_progress = runtime.context.on_progress if runtime.context else None
        if on_progress is not None:
            on_progress("sandbox_preparing")
        binding = await self.sandbox.prepare(key, state.get("sandbox"))
        return {"sandbox": binding}

    async def _ask_user_node(self, state: AgentState, runtime: GraphRuntime[RunContext], config: RunnableConfig):
        original = cast(AIMessage, state["messages"][-1])
        message = normalize_invalid_tool_calls(original)
        prefix = [message] if message is not original else []
        calls = message.tool_calls
        invalid = invalid_tool_receipts(message)
        group = runtime.context.subagents if runtime.context else None
        reason = None
        if self.user_input is None or not self.user_input.enabled_for(config.get("configurable", {}).get("thread_id", "")):
            reason = "ask_user is unavailable in this environment."
        elif len(calls) != 1 or invalid:
            reason = "ask_user MUST be the only call. No calls in this batch were executed."
        elif group is not None and group.uncollected_ids:
            reason = "Collect ALL subagent results with wait_subagent before asking the user."
        if reason:
            return {"messages": [*prefix, *[ToolMessage(content=f"Error: {reason}", name=c["name"], tool_call_id=c["id"]) for c in calls], *invalid]}
        call = calls[0]
        try:
            reply = AskUserTool.pause(call["args"], call["id"])
        except ValidationError as error:
            return {"messages": [ToolMessage(content=f"Error: invalid ask_user questions: {error}", name="ask_user", tool_call_id=call["id"])]}
        answers = AnswerInput(answers=reply["answers"]).model_dump()["answers"]
        return {"messages": [ToolMessage(content=canonical({"answers": answers}), name="ask_user", tool_call_id=call["id"],
                                        additional_kwargs={"user_input": {"request_id": reply["request_id"], "status": "answered", "answer_hash": answer_hash(answers)}})]}

    async def _tools_node(
        self,
        state: AgentState,
        config: RunnableConfig,
        runtime: GraphRuntime[RunContext],
    ) -> dict[str, Any]:
        """执行最后一条模型消息中的工具调用，返回对应结果。"""
        original = cast(AIMessage, state["messages"][-1])
        message = normalize_invalid_tool_calls(original)
        rejected = invalid_tool_receipts(message)
        binding = state.get("sandbox")
        names = {call["name"] for call in message.tool_calls}
        # A process may resume directly at tools, after prepare_sandbox was checkpointed.
        if names.intersection(SANDBOX_TOOLS) and not self.sandbox.is_prepared(binding):
            binding = (await self._prepare_sandbox_node(state, config, runtime))["sandbox"]
        on_progress = runtime.context.on_progress if runtime.context else None
        config = {
            **config,
            "configurable": {
                **config.get("configurable", {}),
                "sandbox": binding,
                "on_progress": on_progress,
            },
        }
        tools = (
            runtime.context.tools
            if runtime.context and runtime.context.tools is not None
            else self.tools
        )
        receipts = await execute_tool_calls(
            message.tool_calls,
            tools,
            config,
            on_progress=on_progress,
        )
        binding = await prepare_web_results(receipts, self.sandbox, config)
        for receipt in rejected:
            receipts.append(receipt)
            if on_progress is not None:
                on_progress("tool_finished", tool_name=receipt.name or "invalid_tool", tool_call_id=receipt.tool_call_id,
                            success=False, text="工具参数不完整，未执行；正在请求模型修正。")
        return {"messages": [*([message] if message is not original else []), *receipts], "sandbox": binding}

    def _should_continue(self, state: AgentState) -> str:
        """没有工具调用则结束；达到上限则进入取消收尾节点。"""
        route = route_after_model(state, self.max_iterations)
        if route == "tools" and any(c["name"] == "ask_user" for c in cast(AIMessage, state["messages"][-1]).tool_calls):
            return "ask_user"
        return "complete" if route == "__end__" and state.get("required_output") else route

    async def _complete_node(self, state: AgentState, config: RunnableConfig, runtime: GraphRuntime[RunContext]) -> dict[str, Any]:
        assert self.completion is not None
        updates = await self.completion.finish(state, config, on_progress=runtime.context.on_progress)
        if updates.get("completion_status") == "repair" and state["iterations"] >= self.max_iterations:
            updates["completion_status"] = "failed"
            updates["messages"] = [*updates.get("messages", []), AIMessage(content="Required output is incomplete: model-call budget exhausted.")]
        elif updates.get("completion_status") == "complete":
            last = cast(AIMessage, state["messages"][-1])
            metadata = dict(last.additional_kwargs)
            metadata.pop("chapterflow_internal", None)
            updates["messages"] = [last.model_copy(update={"additional_kwargs": metadata})]
        return updates

    async def _finish_limit_node(self, state: AgentState) -> dict[str, Any]:
        """取消未执行的工具调用，并添加最终回复。"""
        if state.get("required_output"):
            return {**finish_model_limit(state, "Required output is incomplete: model-call budget exhausted."), "completion_status": "failed"}
        return finish_model_limit(state, NO_RESPONSE)

    # ------------------------------------------------------------------
    # Entry points
    # ------------------------------------------------------------------

    def _run_config(self, session_key: str) -> RunnableConfig:
        """让追踪 session 与 checkpoint thread 使用同一个标识。"""
        if not session_key or len(session_key) > 255:
            raise ValueError("session_key must contain 1 to 255 characters")
        config = build_run_config(session_key, user_id="user", tags=["cli"])
        config["configurable"] = {"thread_id": session_key}
        config["run_name"] = "agent"
        config["recursion_limit"] = self.max_iterations * 3 + 3
        return config

    async def inspect_state(self, session_key: str):
        """读取当前状态和下一步节点，不执行模型或工具。"""
        if self.checkpointer is None:
            raise ValueError("State inspection requires a checkpointer")
        return await self.graph.aget_state(self._run_config(session_key))

    async def process_direct(
        self,
        content: str,
        session_key: str = "cli:direct",
        *,
        on_progress: ProgressCallback | None = None,
        required_output: str | None = None,
        input_metadata: dict | None = None,
    ) -> str:
        async with self.session_guard.hold(session_key):
            async with self._open_run(on_progress) as run_context:
                return await self._process_direct_locked(
                    content, session_key, run_context=run_context, required_output=required_output, input_metadata=input_metadata
                )

    async def _process_direct_locked(
        self, content: str, session_key: str, *, run_context: RunContext, required_output: str | None = None, input_metadata: dict | None = None
    ) -> str:
        """开始一个新回合，只提交新增用户消息，并重置本轮计数。"""
        config = self._run_config(session_key)
        completion_fields = self.completion is not None
        if self.checkpointer is not None:
            info = await self.user_input.inspect(session_key) if self.user_input else None
            snapshot = info.snapshot if info else await self.graph.aget_state(config)
            completion_fields = completion_fields or "required_output" in snapshot.values
            if snapshot.next or (info and info.pending):
                raise UserFacingError(
                    "This thread has unfinished work; use --resume before sending new input."
                )

        base_revision = None
        if required_output is not None:
            if self.completion is None or required_output != self.completion.output_kind:
                raise UserFacingValueError("Unsupported required output for this agent")
            begin_options = {"input_metadata": input_metadata} if input_metadata is not None else {}
            base_revision = await self.completion.begin(config, **begin_options)
        # 只提交新增消息。旧历史由 checkpointer 加载，iterations 是本回合的新预算。
        metadata: dict[str, Any] = {"chapterflow_request": copy.deepcopy(input_metadata)} if input_metadata is not None else {}
        # Freeze the environment on the request so retries and resume reuse the same prefix.
        metadata["turn_environment"] = self.context.build_environment_context(required_output=required_output)
        inputs = {"messages": [HumanMessage(content=content, additional_kwargs=metadata)], "iterations": 0}
        if completion_fields:
            inputs.update(required_output=required_output, completion_base_revision=base_revision,
                          completion_status=None, completion_result=None)
        final = await self._invoke_graph(
            inputs,
            config=config,
            run_context=run_context,
        )
        return self._final_content(final)

    @staticmethod
    def _final_content(final: dict[str, Any]) -> str:
        for item in final.get("__interrupt__", []):
            if isinstance(item.value, dict) and item.value.get("kind") == "ask_user":
                raise UserInputRequired(dict(item.value, request_id=item.id))
        if final.get("required_output") and final.get("completion_status") != "complete":
            raise UserFacingError("Required output is incomplete; inspect working files before starting again.")
        last = final["messages"][-1]
        if isinstance(last, AIMessage) and not (last.tool_calls or last.invalid_tool_calls):
            return last.content if isinstance(last.content, str) else last.text
        return NO_RESPONSE

    async def resume_direct(
        self,
        session_key: str = "cli:direct",
        *,
        on_progress: ProgressCallback | None = None,
    ) -> str:
        async with self.session_guard.hold(session_key):
            async with self._open_run(on_progress) as run_context:
                try:
                    return await self._resume_direct_locked(session_key, run_context=run_context)
                except asyncio.CancelledError:
                    await self._close_cancelled_turn(self._run_config(session_key))
                    raise

    async def _resume_direct_locked(self, session_key: str, *, run_context: RunContext) -> str:
        """继续未完成的回合；已完成则返回已有结果，不存在则报错。"""
        config = self._run_config(session_key)
        if self.checkpointer is None:
            raise ValueError("Resuming requires a checkpointer")
        if self.user_input is not None:
            info = await self.user_input.inspect(session_key)
            if info.question is not None:
                raise UserInputError("answer_required")
            snapshot = (await self.user_input.stabilize(session_key, info)).snapshot
        else:
            snapshot = await self.graph.aget_state(config)
        if not snapshot.values.get("messages"):
            raise UserFacingValueError("No saved conversation exists for this thread")
        if not snapshot.next:
            return self._final_content(snapshot.values)
        if run_context.on_progress is not None and (todos := latest_plan(snapshot.values["messages"])) is not None:
            run_context.on_progress("todo/write", todos=todos)
        final = await self.graph.ainvoke(
            None,
            config=config,
            context=run_context,
            durability="sync",
        )
        return self._final_content(final)

    async def _invoke_graph(self, inputs, *, config, run_context: RunContext):
        """仍在会话锁内收尾取消，避免清理另一轮或重放未完成工具。"""
        try:
            return await self.graph.ainvoke(
                inputs,
                config=config,
                context=run_context,
                durability="sync" if self.checkpointer is not None else None,
            )
        except asyncio.CancelledError:
            await self._close_cancelled_turn(config)
            raise

    async def _close_cancelled_turn(self, config):
        if self.checkpointer is None:
            return
        if self.user_input is not None:
            session = config["configurable"]["thread_id"]
            info = await self.user_input.inspect(session)
            if info.interrupted is not None:
                await self.user_input.cancel(session, info.interrupted["request_id"])
                return
        snapshot = await self.graph.aget_state(config)
        if not snapshot.next:
            return
        messages = snapshot.values.get("messages", [])
        latest_index = next(
            (i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], AIMessage)),
            None,
        )
        latest = messages[latest_index] if latest_index is not None else None
        following = messages[latest_index + 1 :] if latest_index is not None else []
        answered = {m.tool_call_id for m in following if isinstance(m, ToolMessage)}
        updates: list[BaseMessage] = [
            ToolMessage(
                content="Tool result unavailable: turn cancelled. This tool may have partially run; inspect task files before retrying.",
                tool_call_id=call["id"],
                name=call["name"],
            )
            for call in (latest.tool_calls if latest else [])
            if call["id"] not in answered
        ]
        updates.append(
            AIMessage(content="Turn cancelled by user. Previous tool side effects may remain.")
        )
        await self.graph.aupdate_state(config, {"messages": updates}, as_node="finish_limit")

    async def close(self) -> None:
        await self.sandbox.close()

    async def reset_sandbox(self, session_key: str) -> None:
        if self.checkpointer is None:
            raise ValueError("Reset requires a checkpointer")
        async with self.session_guard.hold(session_key):
            config = self._run_config(session_key)
            state = await self.graph.aget_state(config)
            await self.sandbox.destroy(session_key, state.values.get("sandbox"))
            if not state.values.get("messages"):
                return
            messages = state.values["messages"]
            answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
            latest = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
            updates = []
            for call in latest.tool_calls if latest else []:
                if call["id"] not in answered:
                    updates.append(
                        ToolMessage(
                            content="Tool result unavailable: execution environment reset. This tool may have partially run.",
                            tool_call_id=call["id"],
                            name=call["name"],
                        )
                    )
            updates.append(
                AIMessage(
                    content="Execution environment reset. Previous task stopped; conversation history retained."
                )
            )
            await self.graph.aupdate_state(
                config,
                {"sandbox": None, "iterations": 0, "messages": updates},
                as_node="finish_limit",
            )
