"""端到端集成测试：验证 DeepSearchTool 接入 Livingbook（含 DeepSeek、进度流、证据包与索引落盘）及 CLI 入口。"""

import json
from collections.abc import Callable, Sequence
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import InMemorySaver
from typer.testing import CliRunner

from chapterflow.agent.tools.deep_search import MAX_RECEIPT_CHARS, evidence_receipt
from chapterflow.agent.tools.web import WebFetchTool
from chapterflow.cli.commands import app
from chapterflow.config.schema import Config
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from chapterflow.livingbook.workspace import BookWorkspace, create_book
from chapterflow.providers.base import LLMProvider
from chapterflow.research import EvidencePack, Finding, SourceDoc
from tests.integration.test_livingbook_adaptive_loop import MountedFiles


def test_bounded_receipt_samples_across_pack_without_dropping_qualifications():
    url = "https://example.org/facts"
    pack = EvidencePack(
        topic="topic", research_on="2026-12-16", research_brief="private research brief",
        queries_used=["internal query"],
        source_docs=[SourceDoc(id="source_1", url=url)],
        findings=[
            Finding(id=f"finding_{i}", sub_topic="area", claim="fact " * (1000 if i == 0 else 20),
                    qualification=f"only for version {i}", source_id="source_1", source_url=url,
                    excerpt="full evidence " * 100)
            for i in range(48)
        ],
        gaps=["约束" * 2000], warnings=["warning " * 2000],
    )
    content = pack.model_dump_json(indent=2)
    raw = evidence_receipt(pack, "/workspace/work/research/test.json", content)
    assert len(raw) <= MAX_RECEIPT_CHARS
    assert all(text not in raw for text in ("full evidence", "private research brief", "internal query"))
    page = json.loads(raw)
    assert page["sources"] == {"source_1": url}
    assert page["findings"][-1]["id"] == "finding_47"
    assert 0 < page["omitted_findings"] == 48 - len(page["findings"])
    assert page["warning_count"] == page["gap_count"] == 1
    for item in page["findings"]:
        assert item["qualification"] == "only for version " + item["id"].split("_")[1]
        assert item["id"] in content.splitlines()[item["line"]]
    empty = pack.model_copy(update={"findings": [], "source_docs": []})
    page = json.loads(evidence_receipt(empty, "empty.json", empty.model_dump_json(indent=2)))
    assert not page["findings"] and page["warning_count"] == 1



class RoutingProvider(LLMProvider):
    def __init__(self, handler: Callable[[dict[str, Any]], AIMessage]):
        super().__init__()
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    async def chat(
        self,
        messages: Sequence[BaseMessage | dict[str, Any]],
        tools: Sequence[BaseTool | dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        config: RunnableConfig | None = None,
    ) -> AIMessage:
        call = {
            "messages": list(messages),
            "tools": list(tools or []),
            "model": model,
            "config": config or {},
        }
        self.calls.append(call)
        return self._handler(call)

    def get_default_model(self) -> str:
        return "fake/main"


def _prompt_name(call: dict[str, Any]) -> str:
    versions = (call["config"].get("metadata") or {}).get("prompt_versions") or {}
    for candidate in ("research-brief", "research-supervisor", "research-worker", "research-extract", "research-report"):
        if candidate in versions:
            return candidate
    return "livingbook"


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupt, failure", [
    (False, None), (True, None), (False, "citation"), (False, "timeout"), (False, "write"),
])
async def test_livingbook_deep_search_persists_pack_index_and_streams_progress(tmp_path, interrupt, failure, monkeypatch) -> None:
    sandbox = MountedFiles(tmp_path)
    create_book(tmp_path, title="事件循环", book_id=sandbox.session.removeprefix("livingbook:"))
    book = sandbox.book(sandbox.session)
    book.write("work/research/index.json", '[{"path":"old.json"}]', expected_revision=None)
    if failure == "write":
        original_write = BookWorkspace.write

        def fail_report(self, path, *args, **kwargs):
            if path.endswith("report.md"):
                raise OSError("no space")
            return original_write(self, path, *args, **kwargs)

        monkeypatch.setattr(BookWorkspace, "write", fail_report)
    config = Config(
        storage={"root": str(tmp_path)},
        agents={"defaults": {"workspace": str(tmp_path / "harness"), "model": "planner/main"}},
        tools={
            "web": {"search": {"deepseek_api_key": "deepseek-test-key"}},
            "research": {"worker_model": "worker/lite", "report_model": "writer/test", "max_concurrent_units": 2},
        },
        _env_file=None,
    )
    store = LibraryStore(config.library_path)

    supervisor_turn = 0
    worker_turn = 0
    livingbook_turn = 0

    def router(call: dict[str, Any]) -> AIMessage:
        nonlocal supervisor_turn, worker_turn, livingbook_turn
        role = _prompt_name(call)
        if role == "livingbook":
            livingbook_turn += 1
            if livingbook_turn == 1:
                return AIMessage(
                    content="",
                    tool_calls=[{"id": "ds1", "name": "deep_search", "args": {"topic": "浏览器事件循环"}}],
                )
            if interrupt and livingbook_turn == 2:
                raise RuntimeError("interrupted after research")
            receipt = next(m for m in reversed(call["messages"]) if isinstance(m, ToolMessage))
            return AIMessage(content=str(receipt.content))

        if role == "research-brief":
            return AIMessage(content="核实浏览器事件循环中宏任务与微任务的执行顺序。")

        if role == "research-supervisor":
            supervisor_turn += 1
            if supervisor_turn == 1:
                return AIMessage(
                    content="",
                    tool_calls=[{
                        "id": "cr1",
                        "name": "conduct_research",
                        "args": {"research_topic": "宏任务与微任务执行时机"},
                    }],
                )
            return AIMessage(
                content="",
                tool_calls=[{"id": "rc1", "name": "research_complete", "args": {"summary": "证据充分"}}],
            )

        if role == "research-worker":
            worker_turn += 1
            if worker_turn == 1:
                return AIMessage(
                    content="",
                    tool_calls=[{
                        "id": "ws1",
                        "name": "web_search",
                        "args": {"query": "event loop microtask", "kind": "web", "include_content": True},
                    }],
                )
            if worker_turn == 2:
                return AIMessage(
                    content="",
                    tool_calls=[{
                        "id": "wf1",
                        "name": "web_fetch",
                        "args": {"url": "https://developer.mozilla.org/microtasks"},
                    }],
                )
            return AIMessage(content="已完成检索。")

        if role == "research-report":
            if failure == "timeout":
                raise TimeoutError
            return AIMessage(content=(
                "## Summary\n\n任务执行后进入检查点 [F1]，在此清空微任务队列 [F2]。\n\n"
                "## 执行顺序\n\n先运行任务 [F1]，再处理队列 [F2]。\n\n"
                "## Limitations\n\n此处未讨论渲染时机。"
            ).replace("[F2]", "[F99]" if failure == "citation" else "[F2]"))

        if role == "research-extract":
            return AIMessage(content=json.dumps({
                "compressed_research": "宏任务之后立即清空微任务队列。",
                "findings": [
                    {
                        "sub_topic": "宏任务",
                        "claim": "宏任务在微任务检查点之前运行",
                        "source_url": "https://html.spec.whatwg.org/loop",
                        "excerpt": "A task runs before the microtask checkpoint.",
                    },
                    {
                        "sub_topic": "微任务",
                        "claim": "微任务检查点清空微任务队列",
                        "source_url": "https://developer.mozilla.org/microtasks",
                        "excerpt": "The microtask checkpoint drains the microtask queue.",
                    },
                    {
                        "sub_topic": "幻觉",
                        "claim": "编造的摘录应被拦截",
                        "source_url": "https://html.spec.whatwg.org/loop",
                        "excerpt": "Fabricated text.",
                    },
                ],
                "gaps": [],
            }, ensure_ascii=False))

        raise AssertionError(f"Unexpected role: {role}")

    provider = RoutingProvider(router)
    agent = make_livingbook_agent(config, provider, InMemorySaver(), store, sandbox=sandbox)

    # 模拟 DeepSeek 返回一条带正文的结果和一条需要 web_fetch 补读的结果。
    def deepseek_search_mock(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.deepseek.com/v1/tools/search"
        return httpx.Response(200, json={
            "results": [
                {
                    "title": "HTML Living Standard",
                    "url": "https://html.spec.whatwg.org/loop",
                    "snippet": "short snippet",
                    "content": "x" * 7000 + "A task runs before the microtask checkpoint.",
                },
                {
                    "title": "MDN Microtasks",
                    "url": "https://developer.mozilla.org/microtasks",
                    "snippet": "only snippet here",
                    "summary": "Related summary without page content.",
                },
            ]
        })

    search_tool = agent.tools.get("web_search")
    assert search_tool is not None
    search_tool._transport = httpx.MockTransport(deepseek_search_mock)  # type: ignore[attr-defined]

    def deepseek_fetch_mock(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.deepseek.com/v1/tools/fetch"
        assert json.loads(request.content) == {"url": "https://developer.mozilla.org/microtasks"}
        return httpx.Response(200, json={"title": "MDN", "content": "y" * 7000 + "The microtask checkpoint drains the microtask queue."})

    fetch_tool = agent.tools.get("web_fetch")
    assert isinstance(fetch_tool, WebFetchTool)
    fetch_tool._transport = httpx.MockTransport(deepseek_fetch_mock)

    progress: list[dict[str, Any]] = []
    try:
        run = agent.process_direct(
            "帮我先深度研究一下浏览器事件循环",
            sandbox.session,
            on_progress=lambda kind, **kw: progress.append({"kind": kind, **kw}),
        )
        if interrupt:
            with pytest.raises(RuntimeError, match="interrupted after research"):
                await run
            raw_reply = await agent.resume_direct(sandbox.session)
        else:
            raw_reply = await run
        handoff = json.loads(raw_reply)
        pack_path = handoff["path"]
        assert pack_path.startswith("/workspace/work/research/")
        assert handoff["index_path"] == "/workspace/work/research/index.json"

        # 1. 验证证据包已写入沙箱，且幻觉摘录被确定性拦截
        saved_pack = json.loads(book.read(pack_path.removeprefix("/workspace/"))["content"])
        for tool in ("web_search", "web_fetch"):
            assert not (book.directory / "work" / "research" / tool).exists()
            assert any(isinstance(m, ToolMessage) and m.name == tool and len(m.content) > 6000
                       for call in provider.calls if _prompt_name(call) == "research-worker" for m in call["messages"])
        assert len(saved_pack["findings"]) == 2
        assert len(saved_pack["source_docs"]) == 2
        assert any("Fabricated text" in w for w in saved_pack["warnings"])
        assert "research_brief" not in handoff and "queries_used" not in handoff
        writer, = [c for c in provider.calls if _prompt_name(c) == "research-report"]
        assert writer["model"] == "writer/test" and not writer["tools"]
        system, material = writer["messages"]
        assert "宏任务之后" not in system.content
        payload = json.loads(material.content)
        assert payload["worker_notes"] == ["宏任务之后立即清空微任务队列。"]
        assert len(payload["findings"]) == 2
        assert "Fabricated text" not in material.content and "x" * 7000 not in material.content
        assert handoff["finding_count"] == 2 and len(raw_reply) <= MAX_RECEIPT_CHARS
        if failure:
            assert handoff["status"] == "evidence_only" and "report_path" not in handoff
            line = handoff["findings"][0]["line"]
        else:
            assert "findings" not in handoff and "检查点 [F1]" in handoff["summary"]
            assert handoff["report_path"] == pack_path.replace("evidence.json", "report.md")
            report = book.read(handoff["report_path"].removeprefix("/workspace/"))["content"]
            assert handoff["summary"] in report and "https://html.spec.whatwg.org/loop" in report
            assert "执行顺序" in report.splitlines()[handoff["report_sections"][0]["line"] - 1]
            line = handoff["evidence_lines"]["F1"]
        excerpt = saved_pack["findings"][0]["excerpt"]
        assert excerpt not in raw_reply
        readback = await agent.tools.execute(
            "read_file", {"path": pack_path, "offset": line, "limit": 10},
            config=agent._run_config(sandbox.session),
        )
        assert excerpt in readback
        main = [c for c in provider.calls if _prompt_name(c) == "livingbook"]
        assert main[1]["messages"][:len(main[0]["messages"])] == main[0]["messages"]
        assert main[1]["messages"][-1].content == raw_reply
        if interrupt:
            assert main[2]["messages"] == main[1]["messages"]
            assert [t.name for t in main[1]["tools"]] == [t.name for t in main[2]["tools"]]

        # 2. 验证跨章复用索引已更新
        index_entries = json.loads(book.read("work/research/index.json")["content"])
        assert len(index_entries) == 2 and index_entries[0] == {"path": "old.json"}
        assert index_entries[1]["path"] == pack_path
        assert index_entries[1]["finding_count"] == 2
        assert index_entries[1].get("report_path") == handoff.get("report_path")

        # 3. 验证实时进度已透传给上层 on_progress，并绑定了 parent_call_id="ds1"
        research_events = [p for p in progress if p["kind"] == "research_step"]
        assert research_events
        assert any(p["stage"] == "write_report" and p["success"] is (not failure) for p in research_events)
        assert all(p.get("parent_call_id") == "ds1" for p in research_events)
        assert any("正在拆解研究范围" in p.get("text", "") for p in research_events)
        assert any("正在并行调研 1 个子方向" in p.get("text", "") for p in research_events)
        assert any("研究核验完成" in p.get("text", "") for p in research_events)
    finally:
        await agent.close()


def test_cli_research_command_saves_evidence_pack(tmp_path, monkeypatch) -> None:
    cfg = Config(
        storage={"root": str(tmp_path)},
        agents={"defaults": {"workspace": str(tmp_path / "ws"), "model": "planner/cli"}},
        tools={"web": {"search": {"deepseek_api_key": "deepseek-cli-key"}}},
        _env_file=None,
    )

    sup_turn = 0
    w_turn = 0

    def router(call: dict[str, Any]) -> AIMessage:
        nonlocal sup_turn, w_turn
        role = _prompt_name(call)
        if role == "research-brief":
            return AIMessage(content="CLI Brief")
        if role == "research-supervisor":
            sup_turn += 1
            if sup_turn == 1:
                return AIMessage(content="", tool_calls=[
                    {"id": "c1", "name": "conduct_research", "args": {"research_topic": "核心概念"}}
                ])
            return AIMessage(content="", tool_calls=[
                {"id": "c2", "name": "research_complete", "args": {"summary": "完成"}}
            ])
        if role == "research-worker":
            w_turn += 1
            if w_turn == 1:
                return AIMessage(content="", tool_calls=[
                    {"id": "s1", "name": "web_search", "args": {"query": "cli test", "kind": "web", "include_content": True}}
                ])
            return AIMessage(content="完成")
        if role == "research-extract":
            return AIMessage(content=json.dumps({
                "compressed_research": "CLI 总结",
                "findings": [{
                    "sub_topic": "核心概念",
                    "claim": "CLI 测试通过",
                    "source_url": "https://example.org/cli",
                    "excerpt": "CLI verified excerpt.",
                }],
                "gaps": [],
            }, ensure_ascii=False))
        raise AssertionError(f"Unexpected role: {role}")

    from chapterflow.agent.tools.search import WebSearchTool

    real_web_search_cls = WebSearchTool

    def make_fake_search(settings):
        return real_web_search_cls(
            settings=settings,
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={
                "results": [{
                    "title": "CLI Doc",
                    "url": "https://example.org/cli",
                    "snippet": "snippet",
                    "content": "CLI verified excerpt.",
                }]
            })),
        )

    monkeypatch.setattr("chapterflow.config.loader.load_config", lambda: cfg)
    monkeypatch.setattr("chapterflow.cli.commands._make_provider", lambda _cfg: RoutingProvider(router))
    monkeypatch.setattr("chapterflow.agent.tools.search.WebSearchTool", make_fake_search)

    out_file = tmp_path / "pack.json"
    result = CliRunner().invoke(app, ["research", "CLI 主题", "--output", str(out_file)])
    assert result.exit_code == 0, result.output
    assert "有效发现: 1 条" in result.output
    saved = json.loads(out_file.read_text(encoding="utf-8"))
    assert saved["findings"][0]["claim"] == "CLI 测试通过"


@pytest.mark.asyncio
async def test_no_verified_sources_skip_report_and_preserve_broken_index(tmp_path):
    sandbox = MountedFiles(tmp_path)
    create_book(tmp_path, title="证据不足", book_id=sandbox.session.removeprefix("livingbook:"))
    book = sandbox.book(sandbox.session)
    book.write("work/research/index.json", "incomplete", expected_revision=None)
    cfg = Config(storage={"root": str(tmp_path)}, agents={"defaults": {"workspace": str(tmp_path / "ws")}},
                 tools={"web": {"search": {"deepseek_api_key": "test-key"}}}, _env_file=None)
    provider = RoutingProvider(lambda _: AIMessage(content="无来源"))
    agent = make_livingbook_agent(cfg, provider, InMemorySaver(), LibraryStore(cfg.library_path), sandbox=sandbox)
    try:
        reply = await agent.tools.execute("deep_search", {"topic": "待核查"}, config=agent._run_config(sandbox.session))
        result = json.loads(reply)
        assert result["status"] == "no_verified_evidence"
        assert "report_path" not in result
        assert book.read("work/research/index.json")["content"] == "incomplete"
        assert [_prompt_name(c) for c in provider.calls] == ["research-brief", "research-supervisor"]
    finally:
        await agent.close()
