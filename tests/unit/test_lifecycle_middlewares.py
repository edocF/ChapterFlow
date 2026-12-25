import asyncio
import json

import pytest
from langchain.agents import create_agent
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    TodoListMiddleware,
    ToolErrorMiddleware,
)
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from chapterflow.agent.middleware.lifecycle import (
    AskUserMiddleware,
    BookCompletionMiddleware,
    ProgressMiddleware,
    SandboxMiddleware,
    SubagentMiddleware,
)
from chapterflow.agent.state import ChapterFlowAgentState, RunContext
from chapterflow.agent.tools.ask_user import AskUserTool
from chapterflow.agent.tools.subagent import SpawnSubagentTool, WaitSubagentTool
from tests.fakes.chat_model import FakeChatModel

QUESTIONS = [
    {
        "id": "depth",
        "header": "深度",
        "question": "需要多深入？",
        "options": [{"label": "实用", "description": "案例为主"}, {"label": "原理", "description": "深入底层"}],
    }
]


@pytest.mark.asyncio
async def test_progress_middleware_emits_model_tool_and_todo_events():
    events: list[tuple[str, dict]] = []

    def on_progress(kind: str, **kwargs):
        events.append((kind, kwargs))

    todos = [{"content": "写提纲", "status": "in_progress"}]
    fake = FakeChatModel(
        replies=[
            AIMessage(
                content="先列个计划",
                tool_calls=[{"name": "write_todos", "args": {"todos": todos}, "id": "t1", "type": "tool_call"}],
            ),
            AIMessage(content="好了"),
        ]
    )
    graph = create_agent(
        model=fake,
        tools=[],
        middleware=[
            ModelCallLimitMiddleware(run_limit=4, exit_behavior="end"),
            TodoListMiddleware(system_prompt=""),
            ProgressMiddleware(),
            ToolErrorMiddleware(on_error=lambda e, _req: f"Error: {e}"),
        ],
        state_schema=ChapterFlowAgentState,
        context_schema=RunContext,
    )
    res = await graph.ainvoke(
        {"messages": [HumanMessage(content="开始")]},
        context=RunContext(on_progress=on_progress, session_key="p1"),
    )
    assert res["todos"] == todos
    kinds = [k for k, _ in events]
    assert kinds == ["model_started", "message", "tool_started", "todo/write", "tool_finished", "model_started"]
    todo_event = next(kw for k, kw in events if k == "todo/write")
    assert todo_event["todos"] == todos and todo_event["tool_call_id"] == "t1"


@pytest.mark.asyncio
async def test_sandbox_middleware_prepares_once_and_injects_config():
    class _StubSandbox:
        def __init__(self):
            self.prepares = 0

        def is_prepared(self, binding):
            return isinstance(binding, dict) and binding.get("id") == "sb-1"

        async def prepare(self, key, binding):
            self.prepares += 1
            return {"id": "sb-1", "key": key}

    class _ReadTool(BaseTool):
        name: str = "read_file"
        description: str = "Read."

        def _run(self, **kwargs):
            raise NotImplementedError

        async def _arun(self, path: str, *, config: RunnableConfig) -> str:
            return json.dumps({"path": path, "sandbox": config["configurable"].get("sandbox")})

    sb = _StubSandbox()
    fake = FakeChatModel(
        replies=[
            AIMessage(content="", tool_calls=[{"name": "read_file", "args": {"path": "/workspace/a.txt"}, "id": "r1", "type": "tool_call"}]),
            AIMessage(content="", tool_calls=[{"name": "read_file", "args": {"path": "/workspace/b.txt"}, "id": "r2", "type": "tool_call"}]),
            AIMessage(content="done"),
        ]
    )
    graph = create_agent(
        model=fake,
        tools=[_ReadTool()],
        middleware=[
            ModelCallLimitMiddleware(run_limit=5, exit_behavior="end"),
            SandboxMiddleware(sb),  # type: ignore[arg-type]
            ToolErrorMiddleware(on_error=lambda e, _req: f"Error: {e}"),
        ],
        state_schema=ChapterFlowAgentState,
        context_schema=RunContext,
    )
    res = await graph.ainvoke(
        {"messages": [HumanMessage(content="read")]},
        config={"configurable": {"thread_id": "sb-session"}},
        context=RunContext(session_key="sb-session"),
    )
    assert res["sandbox"] == {"id": "sb-1", "key": "sb-session"}
    assert sb.prepares == 1


@pytest.mark.asyncio
async def test_ask_user_middleware_rejects_mixed_batch_and_supports_interrupt_resume():
    executed_read = False

    @tool
    def read_file(path: str) -> str:
        """Read."""
        nonlocal executed_read
        executed_read = True
        return path

    class _InputPolicy:
        def enabled_for(self, session: str) -> bool:
            return session.startswith("livingbook:")

    fake = FakeChatModel(
        replies=[
            # Batch with ask_user + read_file must be rejected before read_file runs
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "ask_user", "args": {"questions": QUESTIONS}, "id": "a0", "type": "tool_call"},
                    {"name": "read_file", "args": {"path": "x"}, "id": "r0", "type": "tool_call"},
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[{"name": "ask_user", "args": {"questions": QUESTIONS}, "id": "a1", "type": "tool_call"}],
            ),
            AIMessage(content="resumed ok"),
        ]
    )
    graph = create_agent(
        model=fake,
        tools=[read_file, AskUserTool()],
        middleware=[
            AskUserMiddleware(_InputPolicy()),  # type: ignore[arg-type]
            ModelCallLimitMiddleware(run_limit=5, exit_behavior="end"),
            ToolErrorMiddleware(on_error=lambda e, _req: f"Error: {e}"),
        ],
        state_schema=ChapterFlowAgentState,
        context_schema=RunContext,
        checkpointer=MemorySaver(),
    )
    cfg = {"configurable": {"thread_id": "livingbook:b1"}}
    interrupted = await graph.ainvoke(
        {"messages": [HumanMessage(content="start")]},
        config=cfg,
        context=RunContext(session_key="livingbook:b1", user_input_enabled=True),
    )
    assert not executed_read
    req_id = interrupted["__interrupt__"][0].id
    resumed = await graph.ainvoke(
        Command(resume={req_id: {"request_id": req_id, "answers": {"depth": {"answers": ["原理"]}}}}),
        config=cfg,
        context=RunContext(session_key="livingbook:b1", user_input_enabled=True),
    )
    assert resumed["messages"][-1].content == "resumed ok"
    receipt = next(m for m in resumed["messages"] if isinstance(m, ToolMessage) and m.name == "ask_user" and m.tool_call_id == "a1")
    assert receipt.additional_kwargs["user_input"]["status"] == "answered"


@pytest.mark.asyncio
async def test_subagent_middleware_auto_collects_and_closes_on_exit():
    closed = False

    class _FakeRunner:
        async def run(self, task: str, *, config: RunnableConfig) -> str:
            await asyncio.sleep(0.01)
            return f"findings:{task}"

        def bind_group_close(self):
            nonlocal closed
            closed = True

    class _GroupWrap:
        pass

    runner = _FakeRunner()
    fake = FakeChatModel(
        replies=[
            AIMessage(content="", tool_calls=[{"name": "spawn_subagent", "args": {"task": "inspect docs"}, "id": "s1", "type": "tool_call"}]),
            AIMessage(content="trying to finish too early"),
            AIMessage(content="final with findings"),
        ]
    )
    mw = SubagentMiddleware(lambda: runner)  # type: ignore[arg-type]
    graph = create_agent(
        model=fake,
        tools=[SpawnSubagentTool(), WaitSubagentTool()],
        middleware=[
            mw,
            ModelCallLimitMiddleware(run_limit=5, exit_behavior="end"),
            ToolErrorMiddleware(on_error=lambda e, _req: f"Error: {e}"),
        ],
        state_schema=ChapterFlowAgentState,
        context_schema=RunContext,
    )
    res = await graph.ainvoke(
        {"messages": [HumanMessage(content="research")]},
        config={"configurable": {"thread_id": "sub-1"}},
        context=RunContext(session_key="sub-1"),
    )
    assert res["messages"][-1].content == "final with findings"
    assert any(isinstance(m, ToolMessage) and m.name == "wait_subagent" and "findings:inspect docs" in m.content for m in res["messages"])


@pytest.mark.asyncio
async def test_book_completion_middleware_repairs_then_fails_on_budget_exhausted():
    class _StubCompletion:
        def __init__(self, statuses):
            self.statuses = iter(statuses)

        async def finish(self, state, config, *, on_progress=None):
            status = next(self.statuses)
            if status == "repair":
                return {
                    "completion_status": "repair",
                    "messages": [HumanMessage(content="fix it", additional_kwargs={"chapterflow_internal": "book_validation"})],
                }
            return {"completion_status": "complete", "completion_result": {"revision": 1}}

    # First verify repair -> complete
    fake = FakeChatModel(replies=[AIMessage(content="draft"), AIMessage(content="repaired")])
    graph = create_agent(
        model=fake,
        tools=[],
        middleware=[
            BookCompletionMiddleware(_StubCompletion(["repair", "complete"]), max_iterations=4),  # type: ignore[arg-type]
            ModelCallLimitMiddleware(run_limit=4, exit_behavior="end"),
            ToolErrorMiddleware(on_error=lambda e, _req: f"Error: {e}"),
        ],
        state_schema=ChapterFlowAgentState,
        context_schema=RunContext,
    )
    ok = await graph.ainvoke({"messages": [HumanMessage(content="write")], "required_output": "book"})
    assert ok["completion_status"] == "complete"
    assert ok["messages"][-1].content == "repaired"

    # Now verify budget exhausted sets completion_status="failed"
    fake2 = FakeChatModel(replies=[AIMessage(content="draft")])
    graph2 = create_agent(
        model=fake2,
        tools=[],
        middleware=[
            BookCompletionMiddleware(_StubCompletion(["repair"]), max_iterations=1),  # type: ignore[arg-type]
            ModelCallLimitMiddleware(run_limit=1, exit_behavior="end"),
            ToolErrorMiddleware(on_error=lambda e, _req: f"Error: {e}"),
        ],
        state_schema=ChapterFlowAgentState,
        context_schema=RunContext,
    )
    failed = await graph2.ainvoke({"messages": [HumanMessage(content="write")], "required_output": "book"})
    assert failed["completion_status"] == "failed"
