from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from chapterflow.agent.context import ContextBuilder
from chapterflow.runtime.runner import AgentRuntime
from tests.integration.test_book_completion import Provider, make


def truncated():
    return AIMessage(content="先写第一课。", invalid_tool_calls=[{
        "id": "broken-write", "name": "write_file", "args": '{"path":"/workspace/goal.md","content":"',
        "error": "Unterminated string",
    }], response_metadata={"finish_reason": "length"})


@pytest.mark.asyncio
async def test_truncated_tool_call_gets_error_receipt_and_model_repairs_without_execution(tmp_path, monkeypatch):
    from chapterflow.agent.tools.filesystem import WriteFileTool

    async def repaired(kwargs):
        receipts = [m for m in kwargs["messages"] if isinstance(m, ToolMessage)]
        assert len(receipts) == 1 and receipts[0].tool_call_id == "broken-write"
        assert "NOT executed" in receipts[0].content
        return AIMessage(content="参数已重新整理，继续讨论。")

    agent, _, sandbox, provider = await make(tmp_path, provider=Provider([truncated(), repaired]))
    execute = AsyncMock(side_effect=AssertionError("invalid call must not execute"))
    monkeypatch.setattr(WriteFileTool, "_arun", execute)
    runtime = AgentRuntime(agent)
    try:
        turn = runtime.start("开始", sandbox.session)
        await turn.wait()
        assert turn.status == "completed" and turn.result == "参数已重新整理，继续讨论。"
        assert len(provider.calls) == 2 and sandbox.prepares == 0
        execute.assert_not_called()
        assert any(e.kind == "tool_finished" and e.success is False for e in [e async for e in turn.events()])
    finally:
        await runtime.close()
        await agent.close()


def test_model_input_repairs_legacy_invalid_call_before_next_user_without_mutating_history(tmp_path):
    history = [HumanMessage(content="开始"), truncated(), HumanMessage(content="为什么停了")]
    builder = ContextBuilder(tmp_path)
    messages = builder.build_model_messages(history)
    index = next(i for i, message in enumerate(messages) if isinstance(message, AIMessage))
    assert isinstance(messages[index + 1], ToolMessage)
    assert messages[index + 1].tool_call_id == "broken-write"
    assert len(history) == 3
    # Already paired calls must never get duplicate receipts.
    paired = [history[0], history[1], messages[index + 1], history[2]]
    assert sum(isinstance(m, ToolMessage) for m in builder.build_model_messages(paired)) == 1


def test_missing_call_id_in_old_cancelled_history_does_not_block_new_request(tmp_path):
    bad = truncated().model_copy(update={"id": "legacy-ai", "invalid_tool_calls": [{"id": None, "name": "write_file", "args": "{"}]})
    history = [HumanMessage(content="开始"), bad, AIMessage(content="已取消"), HumanMessage(content="重新开始")]
    messages = ContextBuilder(tmp_path).build_model_messages(history)
    ai = next(m for m in messages if isinstance(m, AIMessage) and m.invalid_tool_calls)
    receipt = next(m for m in messages if isinstance(m, ToolMessage))
    assert ai.invalid_tool_calls[0]["id"] == receipt.tool_call_id
    assert receipt.tool_call_id and bad.invalid_tool_calls[0]["id"] is None


@pytest.mark.asyncio
async def test_missing_invalid_call_id_is_normalized_before_valid_tools_execute(tmp_path):
    from langchain_core.tools import tool

    from chapterflow.agent.middleware.model_context import InvalidToolCallMiddleware

    first = truncated().model_copy(
        update={
            "id": "ai-1",
            "invalid_tool_calls": [{"id": None, "name": "write_file", "args": "{"}],
            "tool_calls": [{"id": "good-write", "name": "noop", "args": {}, "type": "tool_call"}],
        }
    )
    executed = 0

    @tool
    def noop() -> str:
        """No-op."""
        nonlocal executed
        executed += 1
        return "written"

    from langgraph.checkpoint.memory import InMemorySaver

    from chapterflow.agent.factory import make_agent
    from chapterflow.config.schema import Config

    cfg = Config(storage={"root": str(tmp_path)}, agents={"defaults": {"workspace": str(tmp_path / "h")}}, _env_file=None)
    agent = make_agent(cfg, Provider([first, AIMessage(content="ok")]), InMemorySaver(), extra_tools=[noop])
    try:
        assert isinstance(agent.graph, object)
        assert InvalidToolCallMiddleware is not None
        assert await agent.process_direct("开始", "sess-mixed") == "ok"
        assert executed == 1
        messages = (await agent.inspect_state("sess-mixed")).values["messages"]
        assert len([m for m in messages if isinstance(m, ToolMessage)]) == 2
        normalized = next(m for m in messages if isinstance(m, AIMessage) and m.invalid_tool_calls)
        assert normalized.invalid_tool_calls[0]["id"]
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_invalid_call_repair_obeys_model_budget_and_pairs_final_receipts(tmp_path):
    agent, _, sandbox, provider = await make(tmp_path, provider=Provider([truncated(), truncated()]), max_iterations=2)
    try:
        await agent.process_direct("开始", sandbox.session)
        assert len(provider.calls) == 2
        messages = (await agent.inspect_state(sandbox.session)).values["messages"]
        assert sum(isinstance(m, ToolMessage) for m in messages) == 2
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_pending_legacy_session_can_resume_without_rewriting_its_history(tmp_path):
    async def resumed(kwargs):
        messages = kwargs["messages"]
        broken = next(i for i, m in enumerate(messages) if isinstance(m, AIMessage) and m.invalid_tool_calls)
        assert isinstance(messages[broken + 1], ToolMessage)
        assert messages[broken + 1].tool_call_id == "broken-write"
        return AIMessage(content="已恢复")

    agent, _, sandbox, provider = await make(tmp_path, provider=Provider([resumed]))
    config = agent._run_config(sandbox.session)
    try:
        await agent.graph.aupdate_state(config, {"messages": [HumanMessage(content="开始"), truncated(), HumanMessage(content="为什么停了")],
            "sandbox": None}, as_node="tools")
        assert await agent.resume_direct(sandbox.session) == "已恢复"
        assert len(provider.calls) == 1
        assert not (await agent.inspect_state(sandbox.session)).next
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_valid_and_invalid_calls_in_one_batch_both_receive_results(tmp_path):
    first = truncated().model_copy(update={"tool_calls": [{"id": "read-1", "name": "read_file", "args": {"path": "/workspace/goal.md"}, "type": "tool_call"}]})

    async def repaired(kwargs):
        receipts = [m for m in kwargs["messages"] if isinstance(m, ToolMessage)]
        assert {m.tool_call_id for m in receipts} == {"read-1", "broken-write"}
        return AIMessage(content="继续")

    agent, _, sandbox, provider = await make(tmp_path, provider=Provider([first, repaired]))
    try:
        assert await agent.process_direct("开始", sandbox.session) == "继续"
        assert len(provider.calls) == 2
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_http_does_not_present_a_malformed_call_as_a_finished_assistant_reply(tmp_path):
    from chapterflow.api.app import create_app
    from chapterflow.livingbook.workspace import create_book
    from tests.integration.test_book_http import client_for, config

    create_book(tmp_path, title="试验", goal="目标", book_id="1" * 32)
    agent, _, _, _ = await make(tmp_path, provider=Provider([truncated(), AIMessage(content="真正完成")]))
    runtime = AgentRuntime(agent)
    async with client_for(create_app(config=config(tmp_path), runtime=runtime)) as client:
        assert (await client.post("/books/" + "1" * 32 + "/turns", json={"message": "开始"})).status_code == 202
        await runtime.active_turn.wait()
        page = (await client.get("/books/" + "1" * 32 + "/messages")).json()
        assert [m["content"] for m in page["messages"]] == ["开始", "真正完成"]


@pytest.mark.asyncio
async def test_valid_ask_batched_with_invalid_call_is_rejected_without_asking_or_executing(tmp_path):
    from tests.integration.test_ask_user import ask

    first = truncated().model_copy(update={"tool_calls": ask().tool_calls})
    agent, _, sandbox, _ = await make(tmp_path, provider=Provider([first, AIMessage(content="重新安排")]))
    try:
        assert await agent.process_direct("开始", sandbox.session) == "重新安排"
        assert sandbox.prepares == 0
        messages = (await agent.inspect_state(sandbox.session)).values["messages"]
        assert {m.tool_call_id for m in messages if isinstance(m, ToolMessage)} == {"ask-1", "broken-write"}
    finally:
        await agent.close()
