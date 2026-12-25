import pytest
from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ToolErrorMiddleware
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool

from chapterflow.agent.middleware.lifecycle import ProgressMiddleware
from chapterflow.agent.state import ChapterFlowAgentState, RunContext
from tests.fakes.chat_model import FakeChatModel


@pytest.mark.asyncio
async def test_progress_shows_paths_and_failures_without_raw_arguments():
    @tool
    def write_file(path: str, content: str) -> str:
        """Write."""
        return "Error writing file: schema mismatch"

    @tool
    def exec(command: str) -> str:
        """Exec."""
        return "success"

    events = []

    def record(kind, **data):
        events.append({"kind": kind, **data})

    fake = FakeChatModel(
        replies=[
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "w1", "name": "write_file", "args": {"path": "/workspace/work/book.json", "content": "secret-source"}, "type": "tool_call"},
                    {"id": "e1", "name": "exec", "args": {"command": "echo secret-token"}, "type": "tool_call"},
                ],
            ),
            AIMessage(content="done"),
        ]
    )
    graph = create_agent(
        model=fake,
        tools=[write_file, exec],
        middleware=[
            ModelCallLimitMiddleware(run_limit=4, exit_behavior="end"),
            ProgressMiddleware(),
            ToolErrorMiddleware(on_error=lambda e, _req: f"Error: {e}"),
        ],
        state_schema=ChapterFlowAgentState,
        context_schema=RunContext,
    )
    await graph.ainvoke(
        {"messages": [HumanMessage(content="run")]},
        context=RunContext(on_progress=record, session_key="p"),
    )
    tool_events = [e for e in events if e["kind"] in {"tool_started", "tool_finished"}]
    assert len(tool_events) == 4
    assert [e["kind"] for e in tool_events].count("tool_started") == 2
    assert [e["kind"] for e in tool_events].count("tool_finished") == 2
    write_started = next(e for e in tool_events if e["kind"] == "tool_started" and e["tool_call_id"] == "w1")
    write_finished = next(e for e in tool_events if e["kind"] == "tool_finished" and e["tool_call_id"] == "w1")
    exec_finished = next(e for e in tool_events if e["kind"] == "tool_finished" and e["tool_call_id"] == "e1")
    assert write_started["detail"] == "/workspace/work/book.json"
    assert write_finished["success"] is False
    assert exec_finished["success"] is True
    assert "secret" not in str(events)
