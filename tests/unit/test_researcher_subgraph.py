"""Step 2 单元测试：验证内层 researcher_subgraph 的循环、并行检索、硬护栏、Prompt 追踪与降级逻辑。"""

import json
from collections.abc import Sequence
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import BaseModel

from chapterflow.providers.base import LLMProvider
from chapterflow.research.researcher import build_researcher_subgraph
from chapterflow.research.verifier import build_evidence_pack


class FakeProvider(LLMProvider):
    """按预设顺序返回 AIMessage，并记录每次调用收到的参数与 metadata。"""

    def __init__(self, replies: list[AIMessage]):
        super().__init__()
        self._replies = list(replies)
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
        self.calls.append({
            "messages": list(messages),
            "tools": list(tools or []),
            "model": model,
            "config": config or {},
        })
        return self._replies.pop(0)

    def get_default_model(self) -> str:
        return "fake/model"


class _SearchArgs(BaseModel):
    query: str
    kind: str = "web"
    limit: int = 5
    include_content: bool = True


class FakeSearchTool(BaseTool):
    name: str = "web_search"
    description: str = "Fake search tool"
    args_schema: type[BaseModel] = _SearchArgs
    responses: dict[str, str]

    def _run(self, **kwargs: Any) -> str:
        raise NotImplementedError

    async def _arun(self, query: str, kind: str = "web", limit: int = 5, include_content: bool = True) -> str:
        return self.responses.get(query, json.dumps({"results": []}))


class _FetchArgs(BaseModel):
    url: str


class FakeFetchTool(BaseTool):
    name: str = "web_fetch"
    description: str = "Fake fetch tool"
    args_schema: type[BaseModel] = _FetchArgs
    pages: dict[str, str]

    def _run(self, **kwargs: Any) -> str:
        raise NotImplementedError

    async def _arun(self, url: str) -> str:
        if url not in self.pages:
            return f"Error fetching page: 404 for {url}"
        return f"Source: {url}\n\n{self.pages[url]}"


def _initial_state(topic: str) -> dict[str, Any]:
    return {
        "research_topic": topic,
        "research_messages": [HumanMessage(content=topic)],
        "tool_call_interactions": 0,
        "page_store": {},
        "page_titles": {},
        "queries_used": [],
        "warnings": [],
        "compressed_research": "",
        "findings": [],
        "gaps": [],
    }


@pytest.mark.asyncio
async def test_researcher_parallel_search_fetch_extract_and_verify() -> None:
    search_tool = FakeSearchTool(responses={
        "event loop task": json.dumps({
            "results": [
                {
                    "title": "HTML Living Standard",
                    "source_url": "https://html.spec.whatwg.org/loop#tasks",
                    "snippet": "short snippet",
                    "content": "A task runs before the microtask checkpoint.",
                },
                {
                    "title": "Unread Blog",
                    "source_url": "https://blog.example.org/unread",
                    "snippet": "Only a snippet, never fetched.",
                },
            ]
        }),
        "microtask queue": json.dumps({
            "results": [
                {
                    "title": "MDN Microtasks",
                    "source_url": "https://developer.mozilla.org/microtasks",
                    "snippet": "Snippet only, needs web_fetch.",
                }
            ]
        }),
    })
    fetch_tool = FakeFetchTool(pages={
        "https://developer.mozilla.org/microtasks": "The microtask checkpoint drains the entire microtask queue.",
    })
    provider = FakeProvider([
        # 第 1 轮：并行调用 2 个 web_search
        AIMessage(content="", tool_calls=[
            {"id": "c1", "name": "web_search", "args": {"query": "event loop task", "kind": "web", "include_content": True}},
            {"id": "c2", "name": "web_search", "args": {"query": "microtask queue", "kind": "web", "include_content": True}},
        ]),
        # 第 2 轮：调用 think_tool + web_fetch 补读只有摘要的页面
        AIMessage(content="", tool_calls=[
            {"id": "c3", "name": "think_tool", "args": {"reflection": "已拿到 WHATWG 正文，需要再读 MDN 全文。"}},
            {"id": "c4", "name": "web_fetch", "args": {"url": "https://developer.mozilla.org/microtasks"}},
        ]),
        # 第 3 轮：信息充足，停止调工具
        AIMessage(content="已收集足够的一手正文，准备提取证据。"),
        # 第 4 轮（extract_findings 节点）：返回带代码块外壳的 JSON（故意混入 1 条未读来源的发现给 verifier 拦截）
        AIMessage(content="```json\n" + json.dumps({
            "compressed_research": "宏任务结束后会进入微任务检查点并清空微任务队列。",
            "findings": [
                {
                    "sub_topic": "任务与微任务",
                    "claim": "宏任务在微任务检查点之前执行",
                    "source_url": "https://html.spec.whatwg.org/loop#tasks",
                    "excerpt": "A task runs before the microtask checkpoint.",
                },
                {
                    "sub_topic": "任务与微任务",
                    "claim": "微任务检查点会清空整个微任务队列",
                    "source_url": "https://developer.mozilla.org/microtasks",
                    "excerpt": "The microtask checkpoint drains the entire microtask queue.",
                },
                {
                    "sub_topic": "任务与微任务",
                    "claim": "只看过摘要的不应通过核验",
                    "source_url": "https://blog.example.org/unread",
                    "excerpt": "Only a snippet, never fetched.",
                },
            ],
            "gaps": ["渲染帧触发时机尚未核实"],
        }, ensure_ascii=False) + "\n```"),
    ])

    subgraph = build_researcher_subgraph(
        provider,
        search_tool=search_tool,
        fetch_tool=fetch_tool,
        model="worker/fast-model",
    )
    result = await subgraph.ainvoke(_initial_state("浏览器事件循环中的宏任务与微任务"))

    # 1. 只有真正读到正文的 2 个页面进入 page_store；snippet-only 页面绝不入池
    assert set(result["page_store"].keys()) == {
        "https://html.spec.whatwg.org/loop",
        "https://developer.mozilla.org/microtasks",
    }
    assert result["queries_used"] == ["event loop task", "microtask queue"]
    assert len(result["findings"]) == 3
    assert result["gaps"] == ["渲染帧触发时机尚未核实"]

    # 2. 验证 Langfuse Prompt 版本 metadata 已正确挂载到 provider.chat 的 config 中
    assert provider.calls[0]["model"] == "worker/fast-model"
    assert "research-worker" in provider.calls[0]["config"]["metadata"]["prompt_versions"]
    assert "research-extract" in provider.calls[-1]["config"]["metadata"]["prompt_versions"]

    # 3. 与 Step 1 的 build_evidence_pack 无缝衔接：未读页面被确定性拦截，保留 2 条真证据
    pack = build_evidence_pack(
        topic="浏览器事件循环",
        research_brief="核实宏任务与微任务执行顺序",
        research_on="2026-12-09",
        raw_findings=result["findings"],
        page_store=result["page_store"],
        page_titles=result["page_titles"],
        queries_used=result["queries_used"],
        gaps=result["gaps"],
        extra_warnings=result["warnings"],
    )
    assert len(pack.findings) == 2
    assert len(pack.source_docs) == 2
    assert any("blog.example.org/unread" in w for w in pack.warnings)


@pytest.mark.asyncio
async def test_researcher_hard_guardrail_stops_at_max_iterations() -> None:
    search_tool = FakeSearchTool(responses={
        "q1": json.dumps({
            "results": [{"title": "Doc", "source_url": "https://example.org/doc", "content": "Fact one."}]
        }),
    })
    provider = FakeProvider([
        # 第 1 轮调用搜索
        AIMessage(content="", tool_calls=[{"id": "c1", "name": "web_search", "args": {"query": "q1"}}]),
        # 第 2 轮仍需执行工具，之后直接进入证据提取
        AIMessage(content="", tool_calls=[{"id": "c2", "name": "web_search", "args": {"query": "q2"}}]),
        # 第 3 次调用已经是 extract_findings 节点
        AIMessage(content=json.dumps({
            "compressed_research": "在步数上限内收敛。",
            "findings": [{
                "sub_topic": "test",
                "claim": "事实一",
                "source_url": "https://example.org/doc",
                "excerpt": "Fact one.",
            }],
            "gaps": [],
        }, ensure_ascii=False)),
    ])

    subgraph = build_researcher_subgraph(provider, search_tool=search_tool, max_iterations=2)
    result = await subgraph.ainvoke(_initial_state("测试硬护栏"))

    assert result["tool_call_interactions"] == 2
    assert result["queries_used"] == ["q1", "q2"]
    assert len(result["findings"]) == 1


@pytest.mark.asyncio
async def test_researcher_graceful_degradation_on_empty_pages_and_bad_json() -> None:
    # 场景 A：搜索报错导致 page_store 为空 -> 不应崩溃，也不应浪费一次提取模型调用
    failing_search = FakeSearchTool(responses={"q1": "Error: 请求被限流"})
    provider_a = FakeProvider([
        AIMessage(content="", tool_calls=[{"id": "c1", "name": "web_search", "args": {"query": "q1"}}]),
        AIMessage(content="搜索失败，结束。"),
    ])
    subgraph_a = build_researcher_subgraph(provider_a, search_tool=failing_search)
    res_a = await subgraph_a.ainvoke(_initial_state("限流测试"))
    assert res_a["findings"] == []
    assert any("限流" in w for w in res_a["warnings"])
    assert len(res_a["gaps"]) == 1
    assert len(provider_a.calls) == 2

    # 场景 B：提取节点返回非法 JSON -> 优雅降级记入 warnings，不抛异常
    ok_search = FakeSearchTool(responses={
        "q1": json.dumps({"results": [{"title": "Doc", "source_url": "https://example.org/doc", "content": "Hello"}]})
    })
    provider_b = FakeProvider([
        AIMessage(content="", tool_calls=[{"id": "c1", "name": "web_search", "args": {"query": "q1"}}]),
        AIMessage(content="完成。"),
        AIMessage(content="这不是合法 JSON"),
    ])
    subgraph_b = build_researcher_subgraph(provider_b, search_tool=ok_search)
    res_b = await subgraph_b.ainvoke(_initial_state("坏 JSON 测试"))
    assert res_b["findings"] == []
    assert res_b["compressed_research"] == "这不是合法 JSON"
    assert any("无法解析" in w for w in res_b["warnings"])


@pytest.mark.asyncio
async def test_researcher_tolerant_json_parsing_with_prose_nulls_and_partial_items() -> None:
    ok_search = FakeSearchTool(responses={
        "q1": json.dumps({
            "results": [{"title": "Doc", "source_url": "https://example.org/doc", "content": "Valid excerpt text."}]
        })
    })
    messy_reply = (
        "以下是根据已读页面整理的 JSON 结果：\n```json\n"
        + json.dumps({
            "compressed_research": "整理完成。",
            "findings": [
                {
                    # 缺 sub_topic，且 qualification 为 null
                    "claim": "正常结论",
                    "source_url": "https://example.org/doc",
                    "excerpt": "Valid excerpt text.",
                    "qualification": None,
                },
                {
                    # 缺少 excerpt，只应跳过这一条，不能整批作废
                    "claim": "缺摘录的坏条目",
                    "source_url": "https://example.org/doc",
                    "excerpt": "",
                },
            ],
            "gaps": [],
        }, ensure_ascii=False)
        + "\n```\n希望以上结果有帮助。"
    )
    provider = FakeProvider([
        AIMessage(content="", tool_calls=[{"id": "c1", "name": "web_search", "args": {"query": "q1"}}]),
        AIMessage(content="完成。"),
        AIMessage(content=messy_reply),
    ])
    subgraph = build_researcher_subgraph(provider, search_tool=ok_search)
    res = await subgraph.ainvoke(_initial_state("宽容解析测试"))

    assert len(res["findings"]) == 1
    assert res["findings"][0].claim == "正常结论"
    assert res["findings"][0].sub_topic == "宽容解析测试"
    assert res["findings"][0].qualification == ""
    assert any("跳过缺少必填字段" in w for w in res["warnings"])


def test_parse_extracted_findings_repairs_invalid_escapes_and_salvages_truncated_json() -> None:
    from chapterflow.research.researcher import _parse_extracted_findings

    # 1. 包含未双转义的 LaTeX 反斜杠（\prod、\binom）仍应正常解析
    latex_json = (
        '{"compressed_research": "使用 \\prod 与 \\binom 定义可靠性。",'
        '"findings": [{"sub_topic": "formula", "claim": "公式为 \\prod p_i",'
        '"source_url": "https://example.org/p", "excerpt": "pass^k = \\prod_i r_i", "qualification": ""}],'
        '"gaps": []}'
    )
    extracted, warnings = _parse_extracted_findings(latex_json, default_sub_topic="fallback")
    assert not warnings
    assert len(extracted.findings) == 1
    assert "\\prod" in extracted.findings[0].excerpt

    # 2. length 截断时，仍应抢救出完整的 compressed_research 与前面的完整 finding
    truncated = (
        '```json\n{"compressed_research": "已拿到两条主要定义。",'
        '"findings": ['
        '{"sub_topic": "def", "claim": "定义一", "source_url": "https://example.org/1", "excerpt": "Excerpt 1", "qualification": ""},'
        '{"sub_topic": "def", "claim": "定义二（未写完", "source_url": "https://example.org/2"'
    )
    salvaged, salvage_warnings = _parse_extracted_findings(truncated, default_sub_topic="fallback")
    assert salvaged.compressed_research == "已拿到两条主要定义。"
    assert len(salvaged.findings) == 1
    assert salvaged.findings[0].claim == "定义一"
    assert any("截断" in w for w in salvage_warnings)


@pytest.mark.asyncio
async def test_researcher_extract_parses_markdown_with_latex_and_partial_truncation() -> None:
    class MarkdownProvider(LLMProvider):
        def __init__(self, responses: list[AIMessage]) -> None:
            super().__init__()
            self._responses = list(responses)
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
            self.calls.append({
                "tools": list(tools or []),
                "temperature": temperature,
                "messages": list(messages),
            })
            return self._responses.pop(0)

        def get_default_model(self) -> str:
            return "fake/md"

    ok_search = FakeSearchTool(responses={
        "q1": json.dumps({
            "results": [{
                "title": "Tau-bench Paper",
                "source_url": "https://arxiv.org/html/2406.12045v1",
                "content": "We compute \\binom{c}{k} / \\binom{n}{k} over k trials and def estimate_pass_at_k(n, c, k).",
            }]
        })
    })

    # 1. 含 LaTeX 反斜杠与代码片段的 Markdown 输出应在 temperature=0.0 下无损提取
    md_reply = """## Summary
已获取 pass^k 的组合无偏估计公式与实现线索。

## Findings
### Finding 1
- sub_topic: pass^k 公式
- claim: 使用组合数比值无偏估计所有 k 次试验均成功的概率
- source_url: https://arxiv.org/html/2406.12045v1
- excerpt: We compute \\binom{c}{k} / \\binom{n}{k} over k trials
- qualification:

### Finding 2
- sub_topic: 未写完的截断条目
- claim: 缺 excerpt 的半截条目不应影响 Finding 1"""

    provider = MarkdownProvider([
        AIMessage(content="", tool_calls=[{"id": "c1", "name": "web_search", "args": {"query": "q1"}}]),
        AIMessage(content="完成。"),
        AIMessage(content=md_reply),
    ])
    res = await build_researcher_subgraph(provider, search_tool=ok_search).ainvoke(_initial_state("Markdown 提取测试"))
    assert res["compressed_research"] == "已获取 pass^k 的组合无偏估计公式与实现线索。"
    assert len(res["findings"]) == 1
    assert res["findings"][0].excerpt == "We compute \\binom{c}{k} / \\binom{n}{k} over k trials"
    assert provider.calls[-1]["temperature"] == 0.0
    assert provider.calls[-1]["tools"] == []






@pytest.mark.asyncio
async def test_third_round_fetches_reach_extraction_without_fourth_research_turn():
    url = "https://example.org/valid"
    provider = FakeProvider([
        AIMessage(content="", tool_calls=[{"id": "1", "name": "web_search", "args": {"query": "q"}}]),
        AIMessage(content="", tool_calls=[{"id": "2", "name": "web_fetch", "args": {"url": url + "/bad"}}]),
        AIMessage(content="", tool_calls=[{"id": "3", "name": "web_fetch", "args": {"url": url}}]),
        AIMessage(content=json.dumps({"compressed_research": "Done", "findings": [
            {"sub_topic": "test", "claim": "claim", "source_url": url, "excerpt": "final evidence"}
        ], "gaps": []})),
    ])
    graph = build_researcher_subgraph(provider, search_tool=FakeSearchTool(responses={}),
                                      fetch_tool=FakeFetchTool(pages={url: "final evidence"}), max_iterations=3)
    state = await graph.ainvoke(_initial_state("third turn"))
    assert state["tool_call_interactions"] == 3 and len(provider.calls) == 4
    assert state["page_store"][url] == "final evidence"
    assert "final evidence" in provider.calls[-1]["messages"][-1].content
    assert state["findings"][0].source_url == url
