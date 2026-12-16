import json
from unittest.mock import Mock

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.messages.utils import convert_to_openai_messages
from langgraph.checkpoint.memory import InMemorySaver

from chapterflow.agent.folding import ReadFoldedResult, fold_history
from chapterflow.agent.graph import execute_tool_calls
from chapterflow.agent.tools.registry import ToolRegistry
from chapterflow.agent.tools.todos import TodoWriteTool, due_reminder, latest_plan, render_reminder
from chapterflow.api.schemas.turns import TurnView
from chapterflow.config.schema import TodoConfig, TodoReminderConfig, ToolFoldingConfig
from chapterflow.runtime.runner import AgentRuntime
from tests.integration.test_ask_user import ANSWERS, agent_at, ask


def call(name, ident, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "id": ident, "args": args}])


@pytest.mark.asyncio
async def test_image_rewrite_is_isolated_and_result_survives_resume(tmp_path):
    saver = InMemorySaver()
    query = "海底火山喷发"
    agent, provider, _ = agent_at(tmp_path, saver, [
        call("image_search", "img", query=query),
        AIMessage(content='{"queries":["submarine volcano","undersea eruption"]}'),
        ask(),
    ])
    attempts = []

    def handler(request):
        attempts.append(request.url.params["q"])
        return httpx.Response(200, json={"results": [] if len(attempts) == 1 else [{
            "url": "https://example.org/photo.jpg", "foreign_landing_url": "https://example.org/page",
            "license": "cc0", "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
        }]})

    agent.tools.get("image_search")._transport = httpx.MockTransport(handler)
    turn = AgentRuntime(agent).start("private chapter instructions", "book")
    await turn.wait()
    assert turn.status == "waiting" and attempts == [query, "submarine volcano"]
    first, rewrite, second = provider.calls
    assert len(rewrite["messages"]) == 2 and not rewrite.get("tools")
    assert json.loads(rewrite["messages"][1].content) == {"query": query, "category": "all"}
    assert rewrite["config"]["metadata"]["agent_role"] == "image_query_rewrite"
    messages = second["messages"]
    assert messages[:len(first["messages"])] == first["messages"]
    result = json.loads(messages[-1].content)
    assert result["query"] == query and result["matched_query"] == attempts[-1]
    info = await agent.user_input.inspect("book")
    await agent.user_input.save("book", info.question["request_id"], ANSWERS)
    await agent.close()
    agent, provider, _ = agent_at(tmp_path, saver, [AIMessage(content="ok")])
    resumed = AgentRuntime(agent).start(None, "book", resume=True)
    await resumed.wait()
    assert resumed.status == "completed" and len(provider.calls) == 1
    assert provider.calls[0]["messages"][:len(messages)] == messages
    await agent.close()


@pytest.mark.asyncio
async def test_time_and_plan_preserve_prefix_across_pause_and_resume(tmp_path):
    saver = InMemorySaver()
    todos = [{"content": "核对资料", "status": "in_progress"}]
    done = [{"content": "核对资料", "status": "completed"}]
    agent, provider, _ = agent_at(tmp_path, saver, [call("todo_write", "plan", todos=todos), ask()])
    agent.context.build_environment_context = Mock(return_value="frozen time")
    turn = AgentRuntime(agent).start("开始", "book")
    await turn.wait()
    assert turn.status == "waiting"
    assert TurnView.from_turn(turn).todos == todos
    assert [e.todos async for e in turn.events() if e.kind == "todo/write"] == [todos]
    first, second = [c["messages"] for c in provider.calls]
    assert first == second[:len(first)]
    assert second[-1].content == "Updated todo list: 0 pending, 1 in progress, 0 completed."
    assert "核对资料" not in str(convert_to_openai_messages([second[-1]]))
    assert second[-1].artifact["todos"] == todos
    agent.context.build_environment_context.assert_called_once()
    info = await agent.user_input.inspect("book")
    await agent.user_input.save("book", info.question["request_id"], ANSWERS)
    await agent.close()
    agent, provider, _ = agent_at(tmp_path, saver, [
        call("todo_write", "finish", todos=done), AIMessage(content="ok"), AIMessage(content="next"),
    ])
    agent.context.build_environment_context = Mock(return_value="new time")
    resumed = AgentRuntime(agent).start(None, "book", resume=True)
    await resumed.wait()
    assert resumed.status == "completed"
    assert [e.todos async for e in resumed.events() if e.kind == "todo/write"] == [todos, done]
    third, fourth = [c["messages"] for c in provider.calls]
    assert third[:len(second)] == second and fourth[:len(third)] == third
    assert third[1].content == "frozen time"
    agent.context.build_environment_context.assert_not_called()
    next_turn = AgentRuntime(agent).start("next", "book")
    await next_turn.wait()
    assert next_turn.todos is None and any(m.content == "new time" for m in provider.calls[-1]["messages"])
    await agent.close()


@pytest.mark.asyncio
async def test_deepseek_todo_contract_and_reminder_projection():
    registry = ToolRegistry()
    registry.register(TodoWriteTool(TodoConfig(allow_parallel_in_progress=True)))

    async def write(items, session="one"):
        result, = await execute_tool_calls(
            call("todo_write", "plan", todos=items).tool_calls, registry,
            {"configurable": {"thread_id": session}},
        )
        return result

    a = {"content": "  learn  ", "status": "in_progress"}
    b = {"content": "verify", "status": "in_progress"}
    c = {"content": "next", "status": "pending"}
    plan = await write([a, b, c])
    assert plan.content == "Updated todo list: 1 pending, 2 in progress, 0 completed."
    assert plan.artifact["todos"][0]["content"] == "learn"
    assert (await write([], "")).content == "Error: todo_write requires an owning agent session"
    duplicate = await write([a, {**a, "content": "learn"}])
    assert duplicate.content == 'Error: invalid arguments: todos[1].content duplicates "learn"'
    assert latest_plan([plan, duplicate]) == plan.artifact["todos"]
    assert (await write([{**b, "content": "  "}])).status == "error"
    assert (await write([{**b, "title": "unexpected"}])).status == "error"
    registry.register(TodoWriteTool(TodoConfig(allow_parallel_in_progress=False)))
    assert (await write([a, b])).content == "Error: invalid arguments: at most one task may be in_progress (got 2)"
    assert latest_plan([plan, await write([c])]) == [c]
    assert latest_plan([plan, await write([])]) == []
    legacy = ToolMessage(name="update_todos", tool_call_id="x", content='{"todos":[{"title":"next","status":"pending"}]}')
    assert latest_plan([legacy]) == [c]
    history = [plan, *[AIMessage(content="step") for _ in range(63)], HumanMessage(content="new turn")]
    assert latest_plan(history) is None
    policy = TodoReminderConfig(enabled=True)
    assert due_reminder(history, policy) is None
    history.append(AIMessage(content="step"))
    assert due_reminder(history, TodoReminderConfig()) is None
    reminder = due_reminder(history, policy)
    assert '1. [in_progress] "learn"' in reminder.content
    assert due_reminder([*history, reminder], policy) is None
    for replacement in ([], [{**c, "status": "completed"}]):
        assert due_reminder([await write(replacement), *history[1:]], policy) is None
    bounded = render_reminder([{"content": "长" * 500, "status": "completed"}, b, c], 780)
    assert '2. [in_progress] "verify"' in bounded and "omitted" in bounded
    assert len(bounded.encode("utf-16-le")) <= 1560


@pytest.mark.asyncio
async def test_reminder_appends_once_and_never_replaces_user_request(tmp_path):
    todo = {"content": "check", "status": "pending"}
    agent, provider, _ = agent_at(tmp_path, InMemorySaver(), [
        call("todo_write", "one", todos=[todo]), AIMessage(content="paused"),
        call("todo_write", "clear", todos=[]), AIMessage(content="done"),
    ])
    agent.todo.reminder = TodoReminderConfig(enabled=True, interval_steps=1)
    assert await agent.process_direct("first", "session") == "paused"
    assert await agent.process_direct("second", "session") == "done"
    third, fourth = [c["messages"] for c in provider.calls[2:]]
    assert third[-2].content == "second"
    assert third[-1].additional_kwargs["chapterflow_internal"] == "todo-reminder"
    assert third == fourth[:len(third)]
    snapshot = await agent.inspect_state("session")
    assert latest_plan(snapshot.values["messages"]) == []
    assert sum(m.additional_kwargs.get("chapterflow_internal") == "todo-reminder" for m in snapshot.values["messages"]) == 1
    await agent.close()


def batch(index, text, name="read_file", **args):
    return [call(name, "reused", **args), ToolMessage(
        id=str(index), name=name, content=text, tool_call_id="reused",
    )]


@pytest.mark.asyncio
async def test_folding_is_batched_sticky_reversible_and_preserves_errors():
    policy = ToolFoldingConfig(trigger_tokens=8000, target_tokens=2000, min_savings=4000, keep_batches=1)
    text = "a" * 24000
    history = [
        HumanMessage(content="request"),
        *batch(1, text),
        *batch(2, "Error: " + text),
        *batch(3, "Successfully wrote", "write_file", path="/workspace/test", content=text),
        *batch(4, text),
    ]
    raw = [m.model_dump() for m in history]
    projected, pinned, metrics = fold_history(history, [], policy)
    assert pinned == ["1", "3"] and metrics["new_batches"] == 2
    assert "read_folded_result" in projected[2].content
    assert projected[4] == history[4] and projected[-1] == history[-1]
    assert text not in str(projected[5].tool_calls)
    assert [m.model_dump() for m in history] == raw
    assert fold_history(history, [], policy.model_copy(update={"min_savings": 90000}))[0] == history
    assert fold_history(history, [], policy.model_copy(update={"trigger_tokens": 90000}))[0] == history
    assert fold_history(history, [], policy.model_copy(update={"enabled": False}))[0] == history
    again, ids, metrics = fold_history([*history, AIMessage(content="next")], pinned, policy)
    assert again[:-1] == projected and ids == pinned and metrics["new_batches"] == 0

    async def inspect(session):
        from types import SimpleNamespace
        assert session == "book"
        return SimpleNamespace(values={"messages": history, "folded_results": pinned})

    tool = ReadFoldedResult(inspect)
    config = {"configurable": {"thread_id": "book"}}
    page = json.loads(await tool.ainvoke({"result_id": "1"}, config=config))
    assert page == {"text": text[:6000], "next_offset": 6000}
    assert (await tool.ainvoke({"result_id": "2"}, config=config)).startswith("Error")


def test_incomplete_or_failed_parallel_groups_never_fold():
    ai = AIMessage(content="", tool_calls=[
        {"name": "exec", "args": {}, "id": "a"}, {"name": "exec", "args": {}, "id": "b"},
    ])
    messages = [ai, ToolMessage(id="1", name="exec", tool_call_id="a", content="Exit code: 0\n" + "x" * 450000)]
    for replies in ([], [ToolMessage(id="2", name="exec", tool_call_id="b", content="Exit code: 1")]):
        history = [*messages, *replies, *batch(3, "latest")]
        assert not fold_history(history, [], ToolFoldingConfig(keep_batches=1))[1]


@pytest.mark.asyncio
async def test_model_can_page_original_after_fold_and_checkpoint_reopen(tmp_path, monkeypatch):
    saver = InMemorySaver()
    raw = "head" + "x" * 8000 + "source citation" + "y" * 3000
    execute = ToolRegistry.execute

    async def fake_search(self, name, params, config=None):
        if name == "web_search":
            return raw
        return await execute(self, name, params, config=config)

    monkeypatch.setattr(ToolRegistry, "execute", fake_search)
    policy = ToolFoldingConfig(trigger_tokens=2000, target_tokens=1000, min_savings=500, keep_batches=1)
    agent, provider, _ = agent_at(tmp_path, saver, [
        call("web_search", "s", query="paper"),
        call("todo_write", "p", todos=[{"content": "check", "status": "in_progress"}]),
        ask(),
    ])
    agent.tool_folding = policy
    turn = AgentRuntime(agent).start("research", "book")
    await turn.wait()
    assert turn.status == "waiting"
    state = (await agent.inspect_state("book")).values
    result_id, = state["folded_results"]
    assert next(m for m in state["messages"] if m.id == result_id).content == raw
    folded = provider.calls[-1]["messages"]
    assert result_id in next(m.content for m in folded if m.id == result_id)
    question = (await agent.user_input.inspect("book")).question
    await agent.user_input.save("book", question["request_id"], ANSWERS)
    await agent.close()
    agent, provider, _ = agent_at(tmp_path, saver, [
        call("read_folded_result", "page", result_id=result_id, offset=8004), AIMessage(content="ok"),
    ])
    agent.tool_folding = policy
    assert await agent.resume_direct("book") == "ok"
    assert provider.calls[0]["messages"][:len(folded)] == folded
    assert "source citation" in provider.calls[-1]["messages"][-1].content
    await agent.close()
