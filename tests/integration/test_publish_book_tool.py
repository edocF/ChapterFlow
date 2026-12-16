"""Integration tests for autonomous book publishing via PublishBookTool in normal turns."""

import json

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from chapterflow.agent.tools.image_search import ImageSearchTool
from chapterflow.config.schema import Config
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from tests.integration.test_book_completion import CompletionSandbox, Provider


class WritableSandbox(CompletionSandbox):
    async def filesystem(self, config, operation, **args):
        if operation == "write":
            self.files[args["path"]] = args["content"]
            return {}
        return await super().filesystem(config, operation, **args)


def write_call(path: str, data: object, call_id: str) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {"id": call_id, "name": "write_file", "args": {"path": path, "content": json.dumps(data, ensure_ascii=False)}}
        ],
    )


def publish_call(summary: str, call_id: str) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"id": call_id, "name": "publish_book", "args": {"summary": summary}}],
    )


@pytest.mark.asyncio
async def test_publish_book_tool_validates_repairs_and_saves_in_normal_turn(tmp_path) -> None:
    sandbox = WritableSandbox(data={})
    config = Config(
        storage={"root": str(tmp_path)},
        agents={"defaults": {"workspace": str(tmp_path / "harness")}},
        _env_file=None,
    )
    store = LibraryStore(config.library_path)
    await store.setup()

    chapter_meta = {
        "schema_version": "chapter-package-v1",
        "title": "第一章：主动循环",
        "learning_goal": "理解唤醒与分诊",
        "estimated_minutes": 15,
        "root": "root",
        "sources": [],
        "handoff": {"summary": "理解基础", "next_focus": "降噪"},
    }
    root_el = {"type": "ChapterRoot", "props": {}, "children": ["intro", "illustration", "sources"]}
    intro_el = {"type": "RichText", "props": {"content": "公式 $E = mc^2$ 与正文。"}, "children": []}
    image_url = "https://images.example.org/loop.png"
    source_url = "https://example.org/loop"
    license_url = "https://creativecommons.org/licenses/by/4.0/"

    async def verify_repair_or_saved(kwargs):
        receipt = next(m for m in reversed(kwargs["messages"]) if isinstance(m, ToolMessage))
        payload = json.loads(str(receipt.content))
        if payload["status"] == "repair_needed":
            search = next(m for m in kwargs["messages"] if isinstance(m, ToolMessage) and m.name == "image_search")
            image, = json.loads(str(search.content))["results"]
            illustration = {"type": "Image", "props": {
                "src": image["image_url"], "alt": "Event loop diagram", "attribution": image["attribution"],
            }, "children": []}
            sources = {"type": "SourceList", "props": {"sources": [
                {"title": image["title"], "url": image["source_url"]},
                {"title": "License", "url": image["license_url"]},
            ]}, "children": []}
            return AIMessage(content="", tool_calls=[
                {"id": "w4", "name": "write_file", "args": {"path": "/workspace/work/chapters/ch1/components/intro.json", "content": json.dumps(intro_el, ensure_ascii=False)}},
                {"id": "w5", "name": "write_file", "args": {"path": "/workspace/work/chapters/ch1/assessment.json", "content": "{}"}},
                write_call("/workspace/work/chapters/ch1/components/illustration.json", illustration, "w6").tool_calls[0],
                write_call("/workspace/work/chapters/ch1/components/sources.json", sources, "w7").tool_calls[0],
            ])
        assert payload["status"] == "saved"
        assert payload["book_revision"] == 1
        assert payload["chapter_count"] == 1
        return AIMessage(content="已为你生成第一章。")

    agent = make_livingbook_agent(
        config,
        Provider([
            AIMessage(content="", tool_calls=[{"id": "search", "name": "image_search", "args": {
                "query": "event loop diagram", "category": "illustration", "limit": 1,
            }}]),
            write_call("/workspace/work/book.json", {"chapters": ["ch1"]}, "w1"),
            write_call("/workspace/work/chapters/ch1/chapter.json", chapter_meta, "w2"),
            write_call("/workspace/work/chapters/ch1/components/root.json", root_el, "w3"),
            # 故意先不写 intro.json 就调 publish_book，验证返回 repair_needed
            publish_call("初版", "p1"),
            verify_repair_or_saved,
            publish_call("修复后保存", "p2"),
            verify_repair_or_saved,
        ]),
        InMemorySaver(),
        store,
        sandbox=sandbox,
    )
    search_tool = agent.tools.get("image_search")
    assert isinstance(search_tool, ImageSearchTool)
    search_tool._transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"results": [{
        "url": image_url, "foreign_landing_url": source_url, "title": "Loop diagram", "creator": "Alex",
        "license": "by", "license_version": "4.0", "license_url": license_url,
    }]}))
    events: list[str] = []
    try:
        reply = await agent.process_direct(
            "直接成书吧，请加一张流程图",
            sandbox.session,
            on_progress=lambda kind, **_kw: events.append(kind),
        )
        assert reply == "已为你生成第一章。"
        book_id = sandbox.book(sandbox.session).book_id
        catalog = await store.get_book_catalog(book_id)
        assert catalog is not None
        assert catalog["book_revision"] == 1
        assert len(catalog["chapters"]) == 1
        assert catalog["chapters"][0]["title"] == "第一章：主动循环"
        chapter = await store.get_chapter(book_id, catalog["chapters"][0]["chapter_id"])
        assert chapter is not None
        elements = chapter["render_spec"]["elements"]
        assert "illustration" in elements["root"]["children"]
        assert elements["illustration"]["props"]["src"] == image_url
        assert "Alex" in elements["illustration"]["props"]["attribution"]
        assert [r["url"] for r in elements["sources"]["props"]["sources"]] == [source_url, license_url]
        assert "book_validating" in events
        assert "book_saving" in events
        assert "book_saved" in events
    finally:
        await agent.close()
