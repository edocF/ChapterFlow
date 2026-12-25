from unittest.mock import AsyncMock, Mock
from xml.etree import ElementTree

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from chapterflow.agent.context import ContextBuilder
from chapterflow.agent.factory import make_agent
from chapterflow.config.schema import Config
from chapterflow.livingbook.workspace import BookWorkspace, create_book
from chapterflow.prompts import Prompt, read_local_prompt
from tests.fakes.chat_model import FakeChatModel


@pytest.mark.parametrize("name", ["generic-identity", "livingbook-identity", "agent-instructions"])
def test_identity_is_valid_xml_after_compilation(name):
    template = read_local_prompt(name)
    compiled = Prompt(name=name, template=template).compile(workspace_path="/workspace")
    ElementTree.fromstring(compiled)
    assert "{{workspace_path}}" not in compiled


def test_message_builder_preserves_history_and_tool_pairing(tmp_path):
    builder = ContextBuilder(tmp_path)
    call = {"id": "one", "name": "read_file", "args": {"path": "/workspace/goal.md"}}
    history = [
        HumanMessage(content="previous"),
        AIMessage(content="reply"),
        HumanMessage(content="current"),
        AIMessage(content="", tool_calls=[call]),
        ToolMessage(content="data", tool_call_id="one"),
    ]
    original = list(history)
    messages = builder.build_model_messages(history)
    assert history == original
    assert messages[1:3] == history[:2]
    assert "<environment_context>" in messages[3].content
    assert messages[4:] == history[2:]


@pytest.mark.asyncio
async def test_factory_does_not_automatically_read_or_inject_book_documents(tmp_path, monkeypatch):
    config = Config(
        storage={"root": str(tmp_path)},
        agents={"defaults": {"workspace": str(tmp_path / "workspace")}},
        _env_file=None,
    )
    book = create_book(tmp_path, title="异步", goal="PRIVATE-GOAL-CONTENT")
    monkeypatch.setattr(BookWorkspace, "view", Mock(side_effect=AssertionError("unexpected automatic book read")))
    chat_model = FakeChatModel(replies=[AIMessage(content="reply")])
    agent = make_agent(config, chat_model, InMemorySaver())
    agent.sandbox.prepare = AsyncMock(side_effect=AssertionError("unexpected sandbox connection"))
    try:
        assert await agent.process_direct("我想先聊聊", book["session_key"]) == "reply"
        messages = chat_model.calls[0]["messages"]
        assert all("PRIVATE-GOAL-CONTENT" not in str(message.content) for message in messages)
        agent.sandbox.prepare.assert_not_called()
    finally:
        await agent.close()
