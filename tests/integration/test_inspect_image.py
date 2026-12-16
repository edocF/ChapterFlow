import asyncio
import json
import socket

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from tests.integration.test_book_completion import Provider
from tests.integration.test_book_http import HttpBookSandbox, config

BOOK = "1" * 32
SESSION = f"livingbook:{BOOK}"
IMAGE = "https://images.example.org/diagram.svg"
PREVIEW = "https://images.example.org/diagram.png"
OTHER = "https://images.example.org/unavailable.png"


def call(name, call_id, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "id": call_id, "args": args}])


@pytest.mark.asyncio
@pytest.mark.parametrize("address", ["198.18.0.48", "127.0.0.1"])
async def test_image_loader_leaves_proxy_fake_ip_to_provider_and_rejects_private_dns(monkeypatch, address):
    from chapterflow.agent.tools.inspect_image import load_image_data

    async def resolve(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    if address == "198.18.0.48":
        assert await load_image_data(PREVIEW) == PREVIEW
        with pytest.raises(ValueError, match="SVG"):
            await load_image_data(IMAGE)
    else:
        with pytest.raises(ValueError, match="outside the public internet"):
            await load_image_data(PREVIEW)


@pytest.mark.asyncio
@pytest.mark.parametrize("delivery_failed", [False, True])
async def test_main_agent_receives_native_images_and_checkpoint_retains_only_replayable_references(tmp_path, monkeypatch, delivery_failed):
    cfg = config(tmp_path)
    cfg.agents.defaults.model = "deepseek/deepseek-flash"
    saver = InMemorySaver()
    search_output = json.dumps({"category": "all", "provider": "openverse", "results": [
        {"image_url": IMAGE, "preview_url": PREVIEW}, {"image_url": OTHER},
    ]})
    async def interrupted(_):
        raise RuntimeError("interrupted before model response")

    provider = Provider([
        call("image_search", "search", query="queue"),
        call("inspect_image", "look", image_urls=[IMAGE, OTHER, "https://example.org/arbitrary.jpg"]),
        interrupted,
    ])
    agent = make_livingbook_agent(cfg, provider, saver, LibraryStore(cfg.library_path), sandbox=HttpBookSandbox(tmp_path))
    from chapterflow.agent.tools.registry import ToolRegistry
    execute = ToolRegistry.execute

    async def execute_with_fixture(self, name, args, config=None):
        if name == "image_search":
            return search_output
        return await execute(self, name, args, config=config)

    monkeypatch.setattr(ToolRegistry, "execute", execute_with_fixture)
    loads = []

    async def image_data(url):
        loads.append(url)
        if url == PREVIEW:
            return "data:image/png;base64,TEST_PIXELS"
        raise ValueError("unavailable fixture")

    monkeypatch.setattr("chapterflow.agent.tools.inspect_image.load_image_data", image_data)
    try:
        with pytest.raises(RuntimeError, match="interrupted before model response"):
            await agent.process_direct("这一节讲队列，请选合适的图", SESSION)
        saved = await agent.inspect_state(SESSION)
        receipt, = [m for m in saved.values["messages"] if isinstance(m, ToolMessage) and m.tool_call_id == "look"]
        assert isinstance(receipt.content, str) and PREVIEW in receipt.content and "TEST_PIXELS" not in receipt.content
        assert saved.next == ("agent",)
    finally:
        await agent.close()

    async def choose(kwargs):
        assert kwargs["config"]["metadata"]["chapterflow_vision_turn"] is True
        message, = [m for m in kwargs["messages"] if isinstance(m, ToolMessage) and m.tool_call_id == "look"]
        assert any("这一节讲队列" in str(m.content) for m in kwargs["messages"])
        blocks = message.content
        assert [b["image_url"]["url"] for b in blocks if b["type"] == "image_url"] == ["data:image/png;base64,TEST_PIXELS"]
        assert "unavailable" in blocks[0]["text"]
        return call("image_search", "new-search", query="reference")

    async def finish(kwargs):
        assert kwargs["config"]["metadata"]["chapterflow_vision_turn"] is True
        message, = [m for m in kwargs["messages"] if isinstance(m, ToolMessage) and m.tool_call_id == "look"]
        assert isinstance(message.content, str)
        return AIMessage(content="选好了")

    async def rejected(kwargs):
        await choose(kwargs)
        return AIMessage(content="", response_metadata={"finish_reason": "error"})

    replies = [rejected, finish] if delivery_failed else [choose, finish]
    resumed = make_livingbook_agent(cfg, Provider(replies), saver, LibraryStore(cfg.library_path), sandbox=HttpBookSandbox(tmp_path))
    try:
        assert await resumed.resume_direct(SESSION) == "选好了"
        assert loads == [PREVIEW, OTHER, PREVIEW, OTHER]
        saved = await resumed.inspect_state(SESSION)
        receipt, = [m for m in saved.values["messages"] if isinstance(m, ToolMessage) and m.tool_call_id == "look"]
        assert "TEST_PIXELS" not in receipt.content
        rows = json.loads(receipt.content)["images"]
        expected = "unavailable" if delivery_failed else "viewable"
        assert [r["status"] for r in rows] == [expected, "unavailable", "unavailable"]
        assert rows[1]["reason"]
    finally:
        await resumed.close()
