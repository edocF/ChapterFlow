"""AgentLoop 薄门面（Facade）：组装中间件栈并编译单一可复用 create_agent 图。"""

import asyncio
import copy
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

from langchain.agents import create_agent
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    TodoListMiddleware,
    ToolErrorMiddleware,
)
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver

from chapterflow.agent.context import ContextBuilder
from chapterflow.agent.folding import ReadFoldedResult
from chapterflow.agent.middleware import (
    AskUserMiddleware,
    BookCompletionMiddleware,
    ContextPromptMiddleware,
    InspectImageMiddleware,
    InvalidToolCallMiddleware,
    ProgressMiddleware,
    SandboxMiddleware,
    SubagentMiddleware,
    ToolFoldingMiddleware,
    WebResultMiddleware,
)
from chapterflow.agent.state import ChapterFlowAgentState, RunContext
from chapterflow.agent.subagent import SubagentRunner
from chapterflow.agent.tools.ask_user import AskUserTool, UserInputError, UserInputRequired
from chapterflow.agent.tools.filesystem import (
    EditFileTool,
    ListDirTool,
    ReadFileTool,
    WriteFileTool,
)
from chapterflow.agent.tools.image_search import ImageSearchTool
from chapterflow.agent.tools.inspect_image import InspectImageTool
from chapterflow.agent.tools.registry import ToolRegistry
from chapterflow.agent.tools.search import WebSearchTool
from chapterflow.agent.tools.shell import ExecTool
from chapterflow.agent.tools.subagent import SpawnSubagentTool, WaitSubagentTool
from chapterflow.agent.tools.todos import latest_plan
from chapterflow.agent.tools.web import WebFetchTool
from chapterflow.agent.user_input import UserInput
from chapterflow.config.schema import SandboxConfig, TodoConfig, ToolFoldingConfig, ToolsConfig
from chapterflow.errors import UserFacingError, UserFacingValueError
from chapterflow.runtime.events import ProgressCallback
from chapterflow.sandbox.manager import SandboxManager
from chapterflow.session.lock import SessionGuard
from chapterflow.tracing import build_run_config

NO_RESPONSE = "I've completed processing but have no response to give."


class _UnconfiguredChatModel(BaseChatModel):
    """允许仅用于状态检查/沙箱重置的 AgentLoop（chat_model=None）正常编译图。"""

    @property
    def _llm_type(self) -> str:
        return "unconfigured"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        raise RuntimeError("No chat model is configured for this inspection-only AgentLoop")

    def bind_tools(self, tools, **kwargs):
        return self


def _tool_error_message(error: Exception, request: ToolCallRequest) -> str:
    return f"Error executing {request.tool_call['name']}: {error}"


class AgentLoop:
    """薄门面：持有一个编译好的 create_agent 图，对外提供加锁运行、恢复、状态检查与沙箱重置。"""

    def __init__(
        self,
        chat_model: BaseChatModel | None,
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
        completion: Any = None,
        user_input: bool = False,
        user_input_prefix: str | None = None,
        tool_folding: ToolFoldingConfig | None = None,
        todo: TodoConfig | None = None,
        extra_tools: Sequence[BaseTool] = (),
    ) -> None:
        if max_iterations < 1:
            raise ValueError("max_iterations must be at least 1")
        if user_input and checkpointer is None:
            raise ValueError("User input requires a durable checkpointer")

        self.chat_model = chat_model
        self.workspace = workspace
        self.model = model or getattr(chat_model, "model_name", None)
        self.max_iterations = max_iterations
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.checkpointer = checkpointer
        self.tools_config = tools_config or ToolsConfig()
        self.sandbox = sandbox or SandboxManager(SandboxConfig(), workspace)
        self.session_guard = session_guard or SessionGuard()
        self.completion = completion
        self.user_input = UserInput(self, session_prefix=user_input_prefix) if user_input else None
        self.todo = todo or TodoConfig(allow_parallel_in_progress=True)
        self._tool_folding = tool_folding or ToolFoldingConfig()

        self.context = ContextBuilder(workspace, identity_prompt=identity_prompt)
        # 预编译一次系统提示词，使 prompt_metadata() 在追踪 config 中立即可见。
        self.context.build_system_prompt()

        self.tools = ToolRegistry()
        self._register_default_tools()
        for tool in extra_tools:
            self.tools.register(tool)
        if checkpointer is not None and self._tool_folding.enabled:
            self.tools.register(ReadFoldedResult(self.inspect_state))
        if self.user_input is not None:
            self.tools.register(AskUserTool())
        self.tools.register(SpawnSubagentTool())
        self.tools.register(WaitSubagentTool())

        self._folding_mw = ToolFoldingMiddleware(
            self._tool_folding, enabled=checkpointer is not None
        )
        self._subagent_mw = SubagentMiddleware(self._make_subagent_runner)
        self._ask_user_mw = AskUserMiddleware(
            self.user_input, subagent_middleware=self._subagent_mw
        )
        self.graph = self._build_graph()
        self._model_entry_node = "ModelCallLimitMiddleware.before_model"
        terminal_sources = [
            edge.source
            for edge in self.graph.get_graph().edges
            if edge.target == "__end__" and edge.source.endswith(".after_agent")
        ]
        self._terminal_node = terminal_sources[-1] if terminal_sources else "ModelCallLimitMiddleware.after_model"

    @property
    def tool_folding(self) -> ToolFoldingConfig:
        return self._tool_folding

    @tool_folding.setter
    def tool_folding(self, policy: ToolFoldingConfig) -> None:
        self._tool_folding = policy
        self._folding_mw.policy = policy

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
            WebFetchTool(
                manager=None,
                chat_model=self.chat_model,
                timeout=fetch.timeout,
                max_chars=fetch.max_chars,
                deepseek_api_key=search.deepseek_api_key,
            )
        )
        if search.text_provider:
            self.tools.register(WebSearchTool(settings=search))
        if search.openverse_enabled:
            self.tools.register(ImageSearchTool(settings=search, chat_model=self.chat_model))

    def _make_subagent_runner(self) -> SubagentRunner:
        return SubagentRunner(
            self.chat_model,
            self.sandbox,
            self.model,
            max_tokens=min(self.max_tokens, 4096),
            temperature=self.temperature,
            search_tool=self.tools.get("web_search"),
            image_search_tool=self.tools.get("image_search"),
        )

    def _build_graph(self):
        inspect_tool = self.tools.get("inspect_image")
        middleware = [
            *(
                [BookCompletionMiddleware(self.completion, max_iterations=self.max_iterations)]
                if self.completion is not None
                else []
            ),
            self._subagent_mw,
            self._ask_user_mw,
            InvalidToolCallMiddleware(),
            ProgressMiddleware(),
            ModelCallLimitMiddleware(run_limit=self.max_iterations, exit_behavior="end"),
            TodoListMiddleware(system_prompt=""),
            ContextPromptMiddleware(self.context),
            WebResultMiddleware(self.sandbox),
            self._folding_mw,
            InspectImageMiddleware(inspect_tool if isinstance(inspect_tool, InspectImageTool) else None),
            SandboxMiddleware(self.sandbox),
            ToolErrorMiddleware(on_error=_tool_error_message),
        ]
        return create_agent(
            model=self.chat_model if self.chat_model is not None else _UnconfiguredChatModel(),
            tools=self.tools.get_definitions(),
            middleware=middleware,
            state_schema=ChapterFlowAgentState,
            context_schema=RunContext,
            checkpointer=self.checkpointer,
        )

    # ------------------------------------------------------------------
    # Entry points
    # ------------------------------------------------------------------

    def _run_config(self, session_key: str) -> RunnableConfig:
        """让追踪 session 与 checkpoint thread 使用同一个标识。"""
        if not session_key or len(session_key) > 255:
            raise ValueError("session_key must contain 1 to 255 characters")
        config = build_run_config(session_key, user_id="user", tags=[])
        config["configurable"] = {"thread_id": session_key}
        config["metadata"] = {**config.get("metadata", {}), **self.context.prompt_metadata()}
        config["run_name"] = "agent"
        config["recursion_limit"] = max(25, self.max_iterations * 10 + 10)
        return config

    async def inspect_state(self, session_key: str):
        """读取当前状态和下一步节点，不执行模型或工具。"""
        if self.checkpointer is None:
            raise ValueError("State inspection requires a checkpointer")
        return await self.graph.aget_state(self._run_config(session_key))

    async def process_direct(
        self,
        content: str,
        session_key: str = "direct",
        *,
        on_progress: ProgressCallback | None = None,
        required_output: str | None = None,
        input_metadata: dict | None = None,
    ) -> str:
        async with self.session_guard.hold(session_key):
            run_context = RunContext(
                on_progress=on_progress,
                session_key=session_key,
                user_input_enabled=self.user_input is not None and self.user_input.enabled_for(session_key),
            )
            return await self._process_direct_locked(
                content,
                session_key,
                run_context=run_context,
                required_output=required_output,
                input_metadata=input_metadata,
            )

    async def _process_direct_locked(
        self,
        content: str,
        session_key: str,
        *,
        run_context: RunContext,
        required_output: str | None = None,
        input_metadata: dict | None = None,
    ) -> str:
        config = self._run_config(session_key)
        completion_fields = self.completion is not None
        if self.checkpointer is not None:
            info = await self.user_input.inspect(session_key) if self.user_input else None
            snapshot = info.snapshot if info else await self.graph.aget_state(config)
            completion_fields = completion_fields or "required_output" in snapshot.values
            if snapshot.next or (info and info.pending):
                raise UserFacingError(
                    "This thread has unfinished work; resume before sending new input."
                )

        base_revision = None
        if required_output is not None:
            if self.completion is None or required_output != self.completion.output_kind:
                raise UserFacingValueError("Unsupported required output for this agent")
            begin_options = {"input_metadata": input_metadata} if input_metadata is not None else {}
            base_revision = await self.completion.begin(config, **begin_options)

        metadata: dict[str, Any] = (
            {"chapterflow_request": copy.deepcopy(input_metadata)} if input_metadata is not None else {}
        )
        metadata["turn_environment"] = self.context.build_environment_context(required_output=required_output)
        inputs: dict[str, Any] = {"messages": [HumanMessage(content=content, additional_kwargs=metadata)]}
        if completion_fields:
            inputs.update(
                required_output=required_output,
                completion_base_revision=base_revision,
                completion_status=None,
                completion_result=None,
            )
        final = await self._invoke_graph(inputs, config=config, run_context=run_context)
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
        session_key: str = "direct",
        *,
        on_progress: ProgressCallback | None = None,
    ) -> str:
        async with self.session_guard.hold(session_key):
            run_context = RunContext(
                on_progress=on_progress,
                session_key=session_key,
                user_input_enabled=self.user_input is not None and self.user_input.enabled_for(session_key),
            )
            try:
                return await self._resume_direct_locked(session_key, run_context=run_context)
            except asyncio.CancelledError:
                await self._close_cancelled_turn(self._run_config(session_key))
                raise

    async def _resume_direct_locked(self, session_key: str, *, run_context: RunContext) -> str:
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
        if run_context.on_progress is not None:
            todos = snapshot.values.get("todos") or latest_plan(snapshot.values["messages"])
            if todos is not None:
                run_context.on_progress("todo/write", todos=todos)
        final = await self.graph.ainvoke(
            None,
            config=config,
            context=run_context,
            durability="sync",
        )
        return self._final_content(final)

    async def _invoke_graph(self, inputs: dict[str, Any], *, config: RunnableConfig, run_context: RunContext):
        if self.chat_model is None:
            raise RuntimeError("No chat model is configured for this inspection-only AgentLoop")
        try:
            return await self.graph.ainvoke(
                cast(Any, inputs),
                config=config,
                context=run_context,
                durability="sync" if self.checkpointer is not None else None,
            )
        except asyncio.CancelledError:
            await self._close_cancelled_turn(config)
            raise

    async def _close_cancelled_turn(self, config: RunnableConfig) -> None:
        if self.checkpointer is None:
            return
        if self.user_input is not None:
            session = str(config.get("configurable", {}).get("thread_id", ""))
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
        await self.graph.aupdate_state(config, {"messages": updates}, as_node=self._terminal_node)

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
            updates: list[BaseMessage] = []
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
                {"sandbox": None, "messages": updates},
                as_node=self._terminal_node,
            )
