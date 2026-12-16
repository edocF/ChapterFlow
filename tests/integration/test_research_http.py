"""独立 DeepSearch HTTP/SSE 接口集成测试。"""

import asyncio
import json
from collections.abc import Sequence
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool

from chapterflow.api.app import create_app
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from chapterflow.providers.base import LLMProvider
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer
from tests.integration.test_book_http import HttpBookSandbox, client_for, config


def _prompt_name(config: RunnableConfig | None) -> str:
    versions = ((config or {}).get("metadata") or {}).get("prompt_versions") or {}
    return next(iter(versions.keys()), "")


class ResearchHttpFakeProvider(LLMProvider):
    """配合独立 DeepSearch 路由测试的轻量 Provider。"""

    def __init__(self, *, slow_worker_seconds: float = 0.0) -> None:
        super().__init__()
        self.slow_worker_seconds = slow_worker_seconds
        self.supervisor_turns = 0

    async def chat(
        self,
        messages: Sequence[BaseMessage | dict[str, Any]],
        tools: Sequence[BaseTool | dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        config: RunnableConfig | None = None,
    ) -> AIMessage:
        pname = _prompt_name(config)
        if pname == "research-brief":
            return AIMessage(content="研究简报：验证独立 DeepSearch HTTP 接口。")
        if pname == "research-supervisor":
            self.supervisor_turns += 1
            if self.supervisor_turns == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {"id": "w1", "name": "conduct_research", "args": {"research_topic": "子课题 A"}}
                    ],
                )
            return AIMessage(
                content="",
                tool_calls=[
                    {"id": "done", "name": "research_complete", "args": {"summary": "研究结束"}}
                ],
            )
        if pname == "research-worker":
            if self.slow_worker_seconds > 0:
                await asyncio.sleep(self.slow_worker_seconds)
            if any(getattr(m, "type", "") == "tool" for m in messages):
                return AIMessage(content="子课题 A 收集完毕。")
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "s1",
                        "name": "web_search",
                        "args": {"query": "standalone api test", "kind": "web", "include_content": True},
                    }
                ],
            )
        if pname == "research-extract":
            return AIMessage(
                content=json.dumps(
                    {
                        "compressed_research": "拿到独立 DeepSearch 接口测试证据。",
                        "findings": [
                            {
                                "sub_topic": "子课题 A",
                                "claim": "独立 DeepSearch API 可返回核验后的 EvidencePack",
                                "source_url": "https://example.org/standalone",
                                "excerpt": "Standalone DeepSearch API returns verified evidence.",
                            }
                        ],
                        "gaps": [],
                    },
                    ensure_ascii=False,
                )
            )
        raise AssertionError(f"Unexpected prompt: {pname}")

    def get_default_model(self) -> str:
        return "fake/default"


class _FakeWebSearch(BaseTool):
    name: str = "web_search"
    description: str = "Fake search"

    def _run(self, **kwargs: Any) -> str:
        raise NotImplementedError

    async def _arun(self, **kwargs: Any) -> str:
        return json.dumps(
            {
                "results": [
                    {
                        "title": "Standalone Spec",
                        "source_url": "https://example.org/standalone",
                        "content": "Standalone DeepSearch API returns verified evidence.",
                    }
                ]
            }
        )


@pytest.mark.asyncio
async def test_research_runs_lifecycle_and_sse(tmp_path, monkeypatch) -> None:
    cfg = config(tmp_path)
    cfg.tools.web.search.deepseek_api_key = cfg.tools.web.search.deepseek_api_key.__class__("deepseek-fake")
    monkeypatch.setattr("chapterflow.api.research_routes.WebSearchTool", lambda settings: _FakeWebSearch())

    store = LibraryStore(cfg.library_path)
    await store.setup()
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        provider = ResearchHttpFakeProvider()
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=HttpBookSandbox(tmp_path))
        runtime = AgentRuntime(agent)
        async with client_for(create_app(config=cfg, runtime=runtime)) as client:
            bad = await client.post("/research/runs", json={"topic": "   "})
            assert bad.status_code == 422

            started = await client.post(
                "/research/runs",
                json={"topic": "测试独立 DeepSearch 接口", "research_on": "2026-12-10"},
            )
            assert started.status_code == 202
            payload = started.json()
            run_id = payload["run_id"]
            assert payload["events_url"] == f"/research/runs/{run_id}/events"

            # 消费 SSE 直到连接正常结束（turn_finished 后自动关闭）
            sse_lines: list[str] = []
            async with client.stream("GET", payload["events_url"]) as resp:
                assert resp.status_code == 200
                async for line in resp.aiter_lines():
                    if line:
                        sse_lines.append(line)

            assert any(line.startswith("event: research_step") for line in sse_lines)
            assert any(line.startswith("event: turn_finished") for line in sse_lines)

            result = await client.get(payload["result_url"])
            assert result.status_code == 200
            view = result.json()
            assert view["status"] == "completed"
            assert view["duration_seconds"] >= 0
            assert view["evidence_pack"]["research_on"] == "2026-12-10"
            assert len(view["evidence_pack"]["findings"]) == 1
            assert view["evidence_pack"]["findings"][0]["claim"] == "独立 DeepSearch API 可返回核验后的 EvidencePack"
            assert len(view["events"]) >= 4

            listed = await client.get("/research/runs")
            assert listed.status_code == 200
            assert any(item["run_id"] == run_id for item in listed.json())


@pytest.mark.asyncio
@pytest.mark.parametrize(("retained", "active"), [(1, 4), (2, 1)])
async def test_research_run_cancel_and_404(tmp_path, monkeypatch, retained, active) -> None:
    cfg = config(tmp_path)
    cfg.tools.web.search.deepseek_api_key = cfg.tools.web.search.deepseek_api_key.__class__("deepseek-fake")
    monkeypatch.setattr("chapterflow.api.research_routes.WebSearchTool", lambda settings: _FakeWebSearch())

    store = LibraryStore(cfg.library_path)
    await store.setup()
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        provider = ResearchHttpFakeProvider(slow_worker_seconds=5.0)
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=HttpBookSandbox(tmp_path))
        runtime = AgentRuntime(agent)
        app = create_app(config=cfg, runtime=runtime, max_retained_turns=retained, max_active_research_runs=active)
        async with client_for(app) as client:
            assert (await client.get("/research/runs/nonexistent")).status_code == 404

            started = await client.post("/research/runs", json={"topic": "将被取消的测试"})
            assert started.status_code == 202
            run_id = started.json()["run_id"]

            busy = await client.post("/research/runs", json={"topic": "second"})
            assert busy.status_code == 429
            assert (await client.get(f"/research/runs/{run_id}")).status_code == 200
            await asyncio.sleep(0.05)
            cancelled = await client.post(f"/research/runs/{run_id}/cancel")
            assert cancelled.status_code == 200
            body = cancelled.json()
            assert body["cancelled"] is True
            assert body["run"]["status"] == "cancelled"
            assert (await client.post("/research/runs", json={"topic": "next"})).status_code == 202
            assert (await client.get(f"/research/runs/{run_id}")).status_code == (404 if retained == 1 else 200)
