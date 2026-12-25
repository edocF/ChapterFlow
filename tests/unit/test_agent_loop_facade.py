from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from chapterflow.agent.loop import AgentLoop
from chapterflow.agent.subagent import SubagentRunner
from chapterflow.config.schema import SandboxConfig
from chapterflow.sandbox.manager import SandboxManager
from tests.fakes.chat_model import FakeChatModel


@pytest.mark.asyncio
async def test_agent_loop_compiles_once_and_terminal_node_clears_next_on_reset(tmp_path, monkeypatch):
    @tool
    def extra_ping(x: str) -> str:
        """Extra ping."""
        return f"pong:{x}"

    fake = FakeChatModel(
        replies=[
            AIMessage(content="", tool_calls=[{"name": "extra_ping", "args": {"x": "1"}, "id": "e1", "type": "tool_call"}]),
            AIMessage(content="ok"),
        ]
    )
    saver = InMemorySaver()
    agent = AgentLoop(fake, tmp_path, checkpointer=saver, extra_tools=[extra_ping])
    destroy = AsyncMock()
    monkeypatch.setattr(agent.sandbox, "destroy", destroy)
    try:
        assert agent._model_entry_node == "ModelCallLimitMiddleware.before_model"
        assert agent._terminal_node == "SubagentMiddleware.after_agent"
        assert agent.tools.has("extra_ping")
        reply = await agent.process_direct("hello", "s-facade")
        assert reply == "ok"
        # Simulate an interrupted tool turn then reset_sandbox -> next must be empty
        cfg = agent._run_config("s-facade")
        await agent.graph.aupdate_state(
            cfg,
            {"messages": [AIMessage(content="", tool_calls=[{"name": "read_file", "args": {"path": "x"}, "id": "c-open", "type": "tool_call"}])]},
            as_node="model",
        )
        assert (await agent.inspect_state("s-facade")).next
        await agent.reset_sandbox("s-facade")
        destroy.assert_awaited_once()
        snap = await agent.inspect_state("s-facade")
        assert snap.next == ()
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_agent_loop_inspection_only_raises_when_executing(tmp_path):
    saver = InMemorySaver()
    agent = AgentLoop(None, tmp_path, checkpointer=saver)
    try:
        with pytest.raises(RuntimeError, match="No chat model is configured"):
            await agent.process_direct("hello", "inspect-only")
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_subagent_runner_executes_with_create_agent(tmp_path):
    sb = SandboxManager(SandboxConfig(), tmp_path)
    fake = FakeChatModel(replies=[AIMessage(content="concise finding")])
    runner = SubagentRunner(fake, sb, max_iterations=2)
    res = await runner.run("read goal", config={"configurable": {"thread_id": "t1", "sandbox": {"id": "sb"}}})
    assert res == "Sub-agent result:\nconcise finding"
