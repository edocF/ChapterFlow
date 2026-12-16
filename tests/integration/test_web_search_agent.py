import json

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from chapterflow.agent.factory import make_agent
from chapterflow.agent.tools.image_search import ImageSearchTool
from chapterflow.agent.tools.search import WebSearchTool
from chapterflow.agent.tools.web import WebFetchTool
from chapterflow.config import Config
from chapterflow.config.schema import ToolsConfig, WebSearchConfig
from chapterflow.runtime.runner import AgentRuntime
from tests.integration.test_book_completion import CompletionSandbox, Provider


@pytest.mark.asyncio
@pytest.mark.parametrize("api_base, search_key, expected", [
    (None, "", "official-key"),
    ("https://proxy.example/v1", "", ""),
    ("https://proxy.example/v1", "explicit-key", "explicit-key"),
])
async def test_make_agent_enables_hosted_web_tools_with_an_official_key_only(tmp_path, api_base, search_key, expected):
    cfg = Config(
        agents={"defaults": {"workspace": str(tmp_path)}},
        providers={"deepseek": {"api_key": "official-key", "api_base": api_base}},
        tools={"web": {"search": {"openverse_enabled": False, "deepseek_api_key": search_key}}},
        _env_file=None,
    )
    agent = make_agent(cfg, None, InMemorySaver(), sandbox=CompletionSandbox())
    try:
        assert agent.tools.has("web_search") is bool(expected)
        fetch = agent.tools.get("web_fetch")
        assert isinstance(fetch, WebFetchTool)
        assert fetch.deepseek_api_key.get_secret_value() == expected
        if expected:
            assert "deepseek_api_key" not in fetch.model_dump()
            assert expected not in cfg.tools.model_dump_json()
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_search_registration_respects_anonymous_photos_and_configuration(tmp_path):
    cases = [
        ({}, False, True),
        ({"openverse_enabled": False}, False, False),
        ({"deepseek_api_key": "deepseek-secret", "openverse_enabled": False}, True, False),
        ({"deepseek_api_key": "deepseek-secret", "openverse_enabled": True}, True, True),
    ]
    for keys, expected_web, expected_image in cases:
        cfg = Config(storage={"root": str(tmp_path)}, agents={"defaults": {"workspace": str(tmp_path / "harness")}},
                     tools={"web": {"search": keys}}, _env_file=None)
        agent = make_agent(cfg, None, InMemorySaver(), sandbox=CompletionSandbox())
        try:
            assert agent.tools.has("web_search") is expected_web
            assert agent.tools.has("image_search") is expected_image
            async with agent._open_run(None) as run:
                assert run.subagents.runner.tools.has("web_search") is expected_web
                assert run.subagents.runner.tools.has("image_search") is expected_image
                assert not any(run.subagents.runner.tools.has(name) for name in ["write_file", "exec", "web_fetch", "spawn_subagent"])
        finally:
            await agent.close()


@pytest.mark.asyncio
async def test_search_runs_through_real_graph_and_progress_without_preparing_sandbox(tmp_path):
    async def finish(kwargs):
        reply = next(m for m in reversed(kwargs["messages"]) if isinstance(m, ToolMessage))
        assert json.loads(reply.content)["results"][0]["source_url"] == "https://example.org/docs"
        return AIMessage(content="找到来源了。")

    provider = Provider([AIMessage(content="先查资料。", tool_calls=[{"id": "search-1", "name": "web_search", "args": {"query": "event loop"}}]), finish])
    cfg = Config(storage={"root": str(tmp_path)}, agents={"defaults": {"workspace": str(tmp_path / "harness")}}, _env_file=None)
    sandbox = CompletionSandbox()
    agent = make_agent(cfg, provider, InMemorySaver(), sandbox=sandbox)
    search = WebSearchTool(settings=WebSearchConfig(deepseek_api_key="test-key"), transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={"results": [{"title": "文档", "url": "https://example.org/docs", "snippet": "任务调度"}]})))
    agent.tools.register(search)
    runtime = AgentRuntime(agent)
    try:
        turn = runtime.start("帮我查查", sandbox.session)
        await turn.wait()
        assert turn.status == "completed" and turn.result == "找到来源了。"
        assert sandbox.prepares == 0
        events = [e async for e in turn.events()]
        assert any(e.kind == "tool_started" and e.tool_name == "web_search" for e in events)
        assert any(e.kind == "tool_finished" and e.success is True for e in events)
    finally:
        await runtime.close()
        await agent.close()


@pytest.mark.asyncio
async def test_image_search_runs_through_real_graph_with_stable_prefix_and_no_sandbox(tmp_path):
    async def finish(kwargs):
        reply = next(m for m in reversed(kwargs["messages"]) if isinstance(m, ToolMessage))
        payload = json.loads(reply.content)
        assert payload["provider"] == "openverse" and payload["category"] == "all"
        assert payload["results"][0]["image_url"] == "https://images.example.org/loop.png"
        return AIMessage(content="找到配图了。")

    provider = Provider([
        AIMessage(content="先找配图。", tool_calls=[{"id": "img-1", "name": "image_search", "args": {"query": "event loop"}}]),
        finish,
    ])
    cfg = Config(storage={"root": str(tmp_path)}, agents={"defaults": {"workspace": str(tmp_path / "harness")}}, _env_file=None)
    sandbox = CompletionSandbox()
    agent = make_agent(cfg, provider, InMemorySaver(), sandbox=sandbox)
    img_search = agent.tools.get("image_search")
    assert isinstance(img_search, ImageSearchTool)
    img_search._transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"results": [{
        "title": "Loop", "url": "https://images.example.org/loop.png",
        "foreign_landing_url": "https://example.org/loop", "creator": "Alex",
        "license": "by", "license_version": "4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
    }]}))
    runtime = AgentRuntime(agent)
    try:
        turn = runtime.start("帮我找张图", sandbox.session)
        await turn.wait()
        assert turn.status == "completed" and turn.result == "找到配图了。"
        assert sandbox.prepares == 0
        first, second = provider.calls
        assert first["messages"] == second["messages"][:len(first["messages"])]
        assert [t.name for t in first["tools"]] == [t.name for t in second["tools"]]
        events = [e async for e in turn.events()]
        assert any(e.kind == "tool_started" and e.tool_name == "image_search" for e in events)
        assert any(e.kind == "tool_finished" and e.success is True for e in events)
    finally:
        await runtime.close()
        await agent.close()


@pytest.mark.asyncio
async def test_hosted_fetch_runs_through_real_graph_without_preparing_sandbox(tmp_path):
    url = "https://example.org/docs"

    async def finish(kwargs):
        reply = next(m for m in reversed(kwargs["messages"]) if isinstance(m, ToolMessage))
        assert reply.content.startswith(f"Source: {url}")
        assert "Original page text." in reply.content
        return AIMessage(content="已读原文。")

    provider = Provider([AIMessage(content="", tool_calls=[
        {"id": "fetch-1", "name": "web_fetch", "args": {"url": url}},
    ]), finish])
    cfg = Config(
        agents={"defaults": {"workspace": str(tmp_path)}},
        providers={"deepseek": {"api_key": "test-key"}}, _env_file=None,
    )
    sandbox = CompletionSandbox()
    agent = make_agent(cfg, provider, InMemorySaver(), sandbox=sandbox)
    fetch = agent.tools.get("web_fetch")
    assert isinstance(fetch, WebFetchTool)
    fetch._transport = httpx.MockTransport(lambda _: httpx.Response(
        200, json={"title": "Docs", "content": "Original page text."},
    ))
    try:
        reply = await agent.process_direct("请阅读网页", session_key=sandbox.session)
        assert reply == "已读原文。"
        assert sandbox.prepares == 0
    finally:
        await agent.close()


def test_search_credentials_load_from_env_and_never_export(monkeypatch):
    monkeypatch.setenv("CHAPTERFLOW_TOOLS__WEB__SEARCH__DEEPSEEK_API_KEY", "test-deepseek")
    monkeypatch.setenv("CHAPTERFLOW_TOOLS__WEB__SEARCH__OPENVERSE_ENABLED", "false")
    cfg = Config(_env_file=None)
    search = cfg.tools.web.search
    assert search.deepseek_api_key.get_secret_value() == "test-deepseek"
    assert search.openverse_enabled is False
    assert "test-deepseek" not in cfg.model_dump_json()
    assert ToolsConfig().web.search.timeout == 20
