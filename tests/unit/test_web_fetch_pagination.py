"""验证 Sandbox 默认白名单、WebFetchTool 浏览器式原语（open/scroll/find）。"""

import json
from typing import Any

import httpx
import pytest

from chapterflow.agent.tools.web import WebFetchTool
from chapterflow.config.schema import DEFAULT_SANDBOX_ALLOWED_HOSTS, SandboxConfig
from chapterflow.research.retrieval import extract_retrieval
from chapterflow.research.state import merge_page_stores
from chapterflow.sandbox.policy import validate_allowed_hosts


class _DummyFetchManager:
    def __init__(self, pages: dict[str, str], *, content_type: str = "text/plain") -> None:
        self.pages = pages
        self.content_type = content_type

    async def fetch(self, config: Any, url: str, *, timeout: float) -> dict[str, str]:  # noqa: ASYNC109
        return {"url": url, "content_type": self.content_type, "text": self.pages[url]}


@pytest.mark.asyncio
async def test_deepseek_fetch_returns_markdown_through_browser_actions_without_sandbox():
    url = "https://docs.python.org/3/library/asyncio.html"
    markdown = "# Python docs\n\n" + "Intro paragraph. " * 200 + "\n\n## Task switching\n\nActual text."

    def fetch_page(request):
        assert str(request.url) == "https://api.deepseek.com/v1/tools/fetch"
        assert request.method == "POST"
        assert request.headers["authorization"] == "Bearer deepseek-secret"
        assert json.loads(request.content) == {"url": url}
        return httpx.Response(200, json={"title": "Python docs", "content": markdown})

    tool = WebFetchTool(
        manager=None, deepseek_api_key="deepseek-secret", max_chars=1000,
        transport=httpx.MockTransport(fetch_page),
    )
    opened = await tool.ainvoke({"url": url})
    assert opened.startswith(f"Source: {url}\nAction: open")
    assert "Outline: Python docs | Task switching" in opened
    scrolled = await tool.ainvoke({"url": url, "action": "scroll", "start_char": 1000})
    assert "Range: chars 1000-2000" in scrolled
    found = await tool.ainvoke({"url": url, "action": "find", "query": "Task switching"})
    assert "Actual text." in extract_retrieval("web_fetch", {"url": url}, found).pages[url]


@pytest.mark.asyncio
async def test_deepseek_fetch_rejects_private_url_before_sending_it():
    def fetch_page(_request):
        pytest.fail("A non-public URL was sent to the provider")

    tool = WebFetchTool(
        manager=None, deepseek_api_key="deepseek-secret", transport=httpx.MockTransport(fetch_page),
    )
    result = await tool.ainvoke({"url": "http://127.0.0.1/private"})
    assert result.startswith("Error:") and "公网" in result


def test_default_sandbox_allowed_hosts_valid_and_covers_papers_and_blogs() -> None:
    cfg = SandboxConfig()
    validated = validate_allowed_hosts(cfg.allowed_hosts)
    assert set(DEFAULT_SANDBOX_ALLOWED_HOSTS) <= set(validated)
    for host in ("arxiv.org", "github.com", "www.anthropic.com", "openai.com", "sierra.ai"):
        assert host in validated


@pytest.mark.asyncio
async def test_web_fetch_browser_primitives_open_scroll_find_and_merge() -> None:
    long_doc = (
        "# Paper Title\nOverview introduction.\n"
        + ("Filler paragraph. " * 400)
        + "\n## 3.2 Metrics\nWe define pass^k as the probability that all k trials succeed.\n"
        + ("Trailing appendix. " * 200)
    )
    url = "https://arxiv.org/html/2406.12045v1"
    tool = WebFetchTool(manager=_DummyFetchManager({url: long_doc}), max_chars=2000)

    # 1. open 应返回目录大纲、字符范围以及下一页 scroll 提示
    opened = await tool._arun(url, action="open", config={})
    assert f"Action: open | Range: chars 0-2000 of {len(long_doc)} (truncated=True)" in opened
    assert "Outline: Paper Title | 3.2 Metrics" in opened
    assert 'action="scroll", start_char=2000' in opened

    # 2. scroll 按偏移往后翻页
    scrolled = await tool._arun(url, action="scroll", start_char=2000, config={})
    assert f"Action: scroll | Range: chars 2000-4000 of {len(long_doc)} (truncated=True)" in scrolled

    # 3. find 精确定位长文深处段落并返回字符偏移
    found = await tool._arun(url, action="find", query="3.2 Metrics", config={})
    assert f"Action: find | Query: 3.2 Metrics (1 passages, total_chars={len(long_doc)})" in found
    assert "[Match 1/1 at char " in found
    assert "We define pass^k as the probability that all k trials succeed." in found

    # 4. 多次抓取同一 URL 的不同片段时，page_store 应合并保留而非覆盖
    r1 = extract_retrieval("web_fetch", {"url": url}, opened)
    r2 = extract_retrieval("web_fetch", {"url": url}, found)
    merged = merge_page_stores(r1.pages, r2.pages)
    assert "Overview introduction." in merged[url]
    assert "We define pass^k as the probability that all k trials succeed." in merged[url]

