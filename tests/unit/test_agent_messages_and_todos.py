import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from chapterflow.agent.messages import (
    cancel_tool_call,
    invalid_tool_receipts,
    normalize_invalid_tool_calls,
    repair_invalid_tool_history,
)
from chapterflow.agent.state import ChapterFlowAgentState, RunContext
from chapterflow.agent.tools.subagent import SpawnSubagentTool, WaitSubagentTool
from chapterflow.agent.tools.todos import latest_plan


def test_state_and_run_context_defaults():
    ctx = RunContext()
    assert ctx.on_progress is None
    assert ctx.session_key == ""
    assert ctx.user_input_enabled is False
    annotations = ChapterFlowAgentState.__annotations__
    for field in ("sandbox", "folded_results", "required_output", "completion_base_revision", "completion_status"):
        assert field in annotations


def test_latest_plan_supports_write_todos_and_legacy():
    todos = [{"content": "写第一章", "status": "in_progress"}]
    write_msg = ToolMessage(
        content=f"Updated todo list to {todos}",
        name="write_todos",
        tool_call_id="t1",
    )
    history = [HumanMessage(content="开始"), AIMessage(content="", tool_calls=[{"name": "write_todos", "args": {"todos": todos}, "id": "t1"}]), write_msg]
    assert latest_plan(history) == todos

    # Legacy todo_write artifact remains readable for replay
    legacy = [ToolMessage(content="ok", name="todo_write", tool_call_id="t0", artifact={"type": "todo/write", "todos": todos})]
    assert latest_plan(legacy) == todos


def test_repair_invalid_tool_history_and_cancel_receipt():
    bad = AIMessage(content="", invalid_tool_calls=[{"name": "", "args": "{", "id": "", "error": "json"}])
    norm = normalize_invalid_tool_calls(bad)
    assert norm.invalid_tool_calls[0]["id"].startswith("invalid_")
    receipts = invalid_tool_receipts(norm)
    assert len(receipts) == 1 and receipts[0].additional_kwargs["chapterflow_invalid_tool_call"] is True
    repaired = repair_invalid_tool_history([HumanMessage(content="hi"), bad, AIMessage(content="next")])
    assert isinstance(repaired[2], ToolMessage) and repaired[2].tool_call_id == norm.invalid_tool_calls[0]["id"]
    cancelled = cancel_tool_call({"id": "c1", "name": "read_file"})
    assert cancelled.tool_call_id == "c1" and "limit" in cancelled.content


@pytest.mark.asyncio
async def test_stateless_subagent_tools_read_group_from_configurable():
    class _Group:
        def start(self, task, *, config):
            return f"id:{task}:{config['configurable']['thread_id']}"

        async def wait(self, task_id):
            return f"done:{task_id}"

    spawn = SpawnSubagentTool()
    wait = WaitSubagentTool()
    cfg = {"configurable": {"thread_id": "s1", "subagents": _Group()}}
    started = await spawn.ainvoke({"task": "check files"}, config=cfg)
    assert "id:check files:s1" in started
    assert await wait.ainvoke({"task_id": "id:check files:s1"}, config=cfg) == "done:id:check files:s1"
