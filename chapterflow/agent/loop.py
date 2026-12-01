"""Agent 执行图：agent → tools → agent；无工具调用时结束，达到上限时先补取消回执。"""

import asyncio
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.runtime import Runtime as GraphRuntime

from chapterflow.agent.context import ContextBuilder
from chapterflow.agent.graph import (
    AgentState,
    build_agent_graph,
    execute_tool_calls,
    finish_model_limit,
    route_after_model,
)
from chapterflow.agent.graph import cancel_tool_call as cancel_tool_call
from chapterflow.agent.subagent import SubagentGroup, SubagentRunner
from chapterflow.agent.tools.context import ReadContextTool
from chapterflow.agent.tools.filesystem import (
    EditFileTool,
    ListDirTool,
    ReadFileTool,
    WriteFileTool,
)
from chapterflow.agent.tools.registry import ToolRegistry
from chapterflow.agent.tools.shell import ExecTool
from chapterflow.agent.tools.subagent import SpawnSubagentTool, WaitSubagentTool
from chapterflow.agent.tools.web import WebFetchTool
from chapterflow.config.schema import SandboxConfig, ToolsConfig
from chapterflow.errors import UserFacingError, UserFacingValueError
from chapterflow.providers.base import LLMProvider
from chapterflow.runtime.events import ProgressCallback
from chapterflow.sandbox.manager import SandboxManager
from chapterflow.session.lock import SessionGuard
from chapterflow.tracing import build_run_config

NO_RESPONSE = "I've completed processing but have no response to give."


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
        max_iterations: int = 20,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        checkpointer: BaseCheckpointSaver | None = None,
        tools_config: ToolsConfig | None = None,
        sandbox: SandboxManager | None = None,
        session_guard: SessionGuard | None = None,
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

        self.context = ContextBuilder(workspace)
        self.tools = ToolRegistry()
        self._register_default_tools()
        self.graph = self._build_graph()

    def _register_default_tools(self) -> None:
        """注册沙箱文件、命令、网页读取，以及只读上下文工具。"""
        self.tools.register(ReadFileTool(manager=self.sandbox))
        self.tools.register(WriteFileTool(manager=self.sandbox))
        self.tools.register(EditFileTool(manager=self.sandbox))
        self.tools.register(ListDirTool(manager=self.sandbox))
        self.tools.register(ReadContextTool(workspace=self.workspace))
        shell = self.tools_config.exec
        self.tools.register(
            ExecTool(
                manager=self.sandbox,
                timeout=shell.timeout,
                max_output_chars=shell.max_output_chars,
            )
        )
        fetch = self.tools_config.web.fetch
        self.tools.register(
            WebFetchTool(manager=self.sandbox, timeout=fetch.timeout, max_chars=fetch.max_chars)
        )

    @asynccontextmanager
    async def _open_run(self, on_progress):
        """一轮独立的后台任务组和工具箱；退出前等所有子任务收尾。"""
        runner = SubagentRunner(
            self.provider,
            self.sandbox,
            self.model,
            max_tokens=min(self.max_tokens, 4096),
            temperature=self.temperature,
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
            context_schema=RunContext,
            checkpointer=self.checkpointer,
        )

    async def _agent_node(
        self,
        state: AgentState,
        config: RunnableConfig,
        runtime: GraphRuntime[RunContext],
    ) -> dict[str, Any]:
        """临时组装模型输入，只把新回复写回持久化状态。"""
        if self.provider is None:
            raise RuntimeError("No model provider is configured for this inspection-only AgentLoop")
        model_messages = self.context.build_model_messages(state["messages"])
        on_progress = runtime.context.on_progress if runtime.context else None
        tools = (
            runtime.context.tools
            if runtime.context and runtime.context.tools is not None
            else self.tools
        )
        if on_progress is not None:
            on_progress("model_started")
        # 模板编译后才能记录实际版本；不修改 LangGraph 传入的 config。
        model_config: RunnableConfig = {
            **config,
            "metadata": {**config.get("metadata", {}), **self.context.prompt_metadata()},
        }
        response = await self.provider.chat(
            messages=model_messages,
            tools=tools.get_definitions(),
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            config=model_config,
        )
        if response.response_metadata.get("finish_reason") == "error":
            raise UserFacingError(
                "Model request failed; inspect the model configuration and tracing"
            )
        group = runtime.context.subagents if runtime.context else None
        if not response.tool_calls and group is not None and group.uncollected_ids:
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
            and response.tool_calls
            and isinstance(response.content, str)
            and response.content
        ):
            on_progress("message", text=response.content)
        return {"messages": [response], "iterations": state["iterations"] + 1}

    async def _prepare_sandbox_node(
        self,
        state: AgentState,
        config: RunnableConfig,
        runtime: GraphRuntime[RunContext],
    ) -> dict[str, Any]:
        names = {call["name"] for call in cast(AIMessage, state["messages"][-1]).tool_calls}
        if not names.intersection(
            {
                "exec",
                "read_file",
                "write_file",
                "edit_file",
                "list_dir",
                "web_fetch",
                "spawn_subagent",
            }
        ):
            return {}
        key = config.get("configurable", {}).get("thread_id")
        if not key:
            raise ValueError("Sandbox tools require a session thread_id")
        on_progress = runtime.context.on_progress if runtime.context else None
        if on_progress is not None:
            on_progress("sandbox_preparing")
        binding = await self.sandbox.prepare(key, state.get("sandbox"))
        return {"sandbox": binding}

    async def _tools_node(
        self,
        state: AgentState,
        config: RunnableConfig,
        runtime: GraphRuntime[RunContext],
    ) -> dict[str, Any]:
        """执行最后一条模型消息中的工具调用，返回对应结果。"""
        config = {
            **config,
            "configurable": {**config.get("configurable", {}), "sandbox": state.get("sandbox")},
        }
        on_progress = runtime.context.on_progress if runtime.context else None
        tools = (
            runtime.context.tools
            if runtime.context and runtime.context.tools is not None
            else self.tools
        )
        receipts = await execute_tool_calls(
            cast(AIMessage, state["messages"][-1]).tool_calls,
            tools,
            config,
            on_progress=on_progress,
        )
        return {"messages": receipts}

    def _should_continue(self, state: AgentState) -> str:
        """没有工具调用则结束；达到上限则进入取消收尾节点。"""
        return route_after_model(state, self.max_iterations)

    async def _finish_limit_node(self, state: AgentState) -> dict[str, Any]:
        """取消未执行的工具调用，并添加最终回复。"""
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
    ) -> str:
        async with self.session_guard.hold(session_key):
            async with self._open_run(on_progress) as run_context:
                return await self._process_direct_locked(
                    content, session_key, run_context=run_context
                )

    async def _process_direct_locked(
        self, content: str, session_key: str, *, run_context: RunContext
    ) -> str:
        """开始一个新回合，只提交新增用户消息，并重置本轮计数。"""
        config = self._run_config(session_key)
        if self.checkpointer is not None:
            snapshot = await self.graph.aget_state(config)
            if snapshot.next:
                raise UserFacingError(
                    "This thread has unfinished work; use --resume before sending new input."
                )
            if snapshot.values.get("sandbox"):
                await self.sandbox.prepare(session_key, snapshot.values["sandbox"])

        # 只提交新增消息。旧历史由 checkpointer 加载，iterations 是本回合的新预算。
        final = await self._invoke_graph(
            {"messages": [HumanMessage(content=content)], "iterations": 0},
            config=config,
            run_context=run_context,
        )
        return self._final_content(final)

    @staticmethod
    def _final_content(final: dict[str, Any]) -> str:
        last = final["messages"][-1]
        if isinstance(last, AIMessage) and not last.tool_calls:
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
        snapshot = await self.graph.aget_state(config)
        if not snapshot.values.get("messages"):
            raise UserFacingValueError("No saved conversation exists for this thread")
        if not snapshot.next:
            return self._final_content(snapshot.values)
        if snapshot.values.get("sandbox"):
            await self.sandbox.prepare(session_key, snapshot.values["sandbox"])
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
