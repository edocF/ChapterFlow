import asyncio
import json
import uuid

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import SecretStr

from chapterflow.agent.tools.search import WebSearchTool
from chapterflow.agent.web_results import WEB_INLINE_CHARS, prepare_web_results, web_model_message
from chapterflow.api.app import create_app
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from chapterflow.livingbook.workspace import BookWorkspace, create_book
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer
from tests.fakes.book_sources import documents
from tests.integration.test_ask_user import ANSWERS, ask
from tests.integration.test_book_completion import Provider
from tests.integration.test_book_http import HttpBookSandbox, client_for, config
from tests.unit.livingbook.test_learning_events import batch, event

BOOK = "1" * 32
SESSION = f"livingbook:{BOOK}"
URL = f"/books/{BOOK}"


class MountedFiles(HttpBookSandbox):
    """Use normal file tools against a disk-backed stand-in for the mounted book."""

    async def filesystem(self, config, operation, **kwargs):
        book = self.book(config["configurable"]["thread_id"])
        path = kwargs["path"].removeprefix("/workspace/")
        if operation == "read":
            return book.read(path)
        if operation == "list":
            return {"entries": book.list_dir(path), "truncated": False}
        if operation == "write":
            try:
                revision = book.read(path)["revision"]
            except FileNotFoundError:
                revision = None
            return book.write(path, kwargs["content"], expected_revision=revision)
        raise AssertionError(operation)


def chapter_sources(key="01", title="理解事件循环"):
    data = documents(key)
    prefix = f"/workspace/work/chapters/{key}/"
    data[prefix + "chapter.json"]["title"] = title
    data[prefix + "components/root.json"]["children"].append("question")
    data[prefix + "components/question.json"] = {"type": "ChoiceQuestion", "props": {
        "interaction_id": "q1", "prompt": "等待时是否能运行另一任务？", "selection": "single",
        "options": [{"id": "a", "label": "能"}, {"id": "b", "label": "不能"}]}, "children": []}
    data[prefix + "assessment.json"] = {"q1": {"kind": "choice", "correct_option_ids": ["a"], "explanation": "等待时可以让出执行"}}
    if key != "01":
        data["/workspace/work/book.json"] = {"chapters": ["01", key]}
    return data


@pytest.mark.asyncio
async def test_cancel_append_preserves_partial_source_and_saved_book(tmp_path):
    first = await create_first(tmp_path)
    cfg = config(tmp_path)
    store = LibraryStore(cfg.library_path)
    entered = asyncio.Event()

    async def wait_after_write(_):
        entered.set()
        await asyncio.Event().wait()

    partial = {path: value for path, value in chapter_sources("02").items() if path.endswith("/chapter.json")}
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        provider = Provider([write_sources(partial), wait_after_write])
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=MountedFiles(tmp_path), user_input=True)
        runtime = AgentRuntime(agent)
        async with client_for(create_app(config=cfg, runtime=runtime)) as client:
            started = await client.post(URL + "/turns", json=await append_body(client, first))
            assert started.status_code == 202
            await asyncio.wait_for(entered.wait(), timeout=10)
            cancelled = await client.post(started.json()["cancel_url"])
            assert cancelled.json()["turn"]["status"] == "cancelled"
            assert (tmp_path / "books" / BOOK / "work/chapters/02/chapter.json").is_file()
            saved = await store.get_book_catalog(BOOK)
            assert saved["book_revision"] == 1 and saved["chapters"] == [first]
            assert len((await store.list_learning_events(BOOK))["events"]) == 1
            assert not (await client.get(URL + "/execution")).json()["pending"]


def write_sources(data):
    return AIMessage(content="正在写本次章节。", tool_calls=[{"id": uuid.uuid4().hex, "name": "write_file",
        "args": {"path": path, "content": value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}}
        for path, value in data.items()])


async def create_first(root, *, with_research=False):
    cfg = config(root)
    create_book(root, title="异步", goal="理解调度", book_id=BOOK)
    store = LibraryStore(cfg.library_path)
    await store.setup()
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        replies = [write_sources(chapter_sources()), AIMessage(content="第一章已写好")]
        if with_research:
            cfg.tools.web.search.deepseek_api_key = SecretStr("test-key")
            replies.insert(0, AIMessage(content="", tool_calls=[{
                "id": "first-search", "name": "web_search", "args": {"query": "first lookup"},
            }]))
        provider = Provider(replies)
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=MountedFiles(root), user_input=True)
        if with_research:
            search = agent.tools.get("web_search")
            assert isinstance(search, WebSearchTool)
            search._transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"results": [
                {"url": f"https://example.org/{i}", "title": "第一章搜索原文",
                 "snippet": "重复片段", "summary": "摘要" * 1200 + "ONLY_ON_DEMAND"} for i in range(3)
            ]}))
        runtime = AgentRuntime(agent)
        async with client_for(create_app(config=cfg, runtime=runtime)) as client:
            assert (await client.post(URL + "/turns", json={"message": "写第一章", "required_output": "book"})).status_code == 202
            await runtime.active_turn.wait()
            assert runtime.active_turn.status == "completed", runtime.active_turn.error
            if with_research:
                messages = provider.calls[1]["messages"]
                assert messages[:len(provider.calls[0]["messages"])] == provider.calls[0]["messages"]
                visible = next(m for m in messages if getattr(m, "tool_call_id", None) == "first-search")
                assert len(visible.content) <= WEB_INLINE_CHARS
                assert "ONLY_ON_DEMAND" not in visible.content and "重复片段" not in visible.content
                path, = json.loads(visible.content)["saved_paths"]
                original = BookWorkspace(root, BOOK).read(path.removeprefix("/workspace/"))["content"]
                state = await agent.inspect_state(SESSION)
                assert any(m.content == original for m in state.values["messages"])
            first = (await client.get(URL)).json()["chapters"][0]
            assert (await client.post(URL + "/events", json=batch(event(first, payload={"selected": ["b"]})))).status_code == 200
            return first


async def append_body(client, first):
    query = {"chapter_id": first["chapter_id"], "chapter_version": first["version"]}
    view = (await client.get(URL + "/learning-feedback", params=query)).json()
    return {"message": "参考反馈新增一章", "required_output": "book", "chapter_action": "append_one",
            "expected_book_revision": view["book_revision"], "learning_feedback": {**query, "through_seq": view["through_seq"]}}


@pytest.mark.asyncio
async def test_fetch_archives_only_returned_pages_per_book_without_checkpoint(tmp_path):
    cfg = config(tmp_path)
    cfg.tools.web.search.deepseek_api_key = SecretStr("test-key")
    create_book(tmp_path, title="第一本", book_id=BOOK)
    other = create_book(tmp_path, title="第二本")
    sandbox = MountedFiles(tmp_path)
    url = "https://example.org/paper?token=private"
    calls = [{"id": str(i), "name": "web_fetch", "args": {"url": url, "start_char": start, "max_chars": 8000}}
             for i, start in enumerate([0, 0, 8000])]
    calls.append({"id": "bad", "name": "web_fetch", "args": {"url": "file:///bad"}})
    provider = Provider([AIMessage(content="", tool_calls=calls), AIMessage(content="完成")])
    agent = make_livingbook_agent(cfg, provider, None, LibraryStore(cfg.library_path), sandbox=sandbox)
    fetch = agent.tools.get("web_fetch")
    fetch._transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"content": "甲" * 7998 + "尾部第二页"}))
    try:
        await agent.process_direct("读取网页", SESSION)
        first, duplicate, second, error = [m.content for m in provider.calls[1]["messages"] if isinstance(m, ToolMessage)]
        assert first == duplicate and len(first) <= WEB_INLINE_CHARS and "尾部" not in first
        assert "第二页" in second and "read_file" not in second and error.startswith("Error")
        book = sandbox.book(SESSION)
        folder = "work/research/web_fetch"
        entry, = book.list_dir(folder)
        assert "private" not in entry["name"] and entry["name"] in first
        saved = book.read(folder + "/" + entry["name"])["content"]
        assert "尾部" in saved and "第二页" not in saved
        assert not sandbox.book(other["session_key"]).list_dir("work/research")
        assert sandbox.prepares == 0
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_web_preview_boundary_and_unavailable_book(tmp_path):
    sandbox = MountedFiles(tmp_path)
    create_book(tmp_path, title="边界", book_id=BOOK)
    result = "Source: https://example.org\nAction: open\n\n".ljust(WEB_INLINE_CHARS, "a")
    receipt = ToolMessage(content=result, name="web_fetch", tool_call_id="fetch")
    await prepare_web_results([receipt], sandbox, {"configurable": {"thread_id": SESSION}})
    assert web_model_message(receipt) is receipt
    assert not sandbox.book(SESSION).list_dir("work/research")
    receipt.content += "b"
    await prepare_web_results([receipt], sandbox, {"configurable": {"thread_id": "livingbook:" + "0" * 32}})
    assert web_model_message(receipt) is receipt and receipt.content.endswith("b")
    await prepare_web_results([receipt], sandbox, {"configurable": {"thread_id": SESSION}})
    assert len(web_model_message(receipt).content) == WEB_INLINE_CHARS
    assert len(sandbox.book(SESSION).list_dir("work/research/web_fetch")) == 1


@pytest.mark.asyncio
async def test_web_preview_survives_checkpoint_reopen_without_rewriting_files(tmp_path):
    cfg = config(tmp_path)
    cfg.tools.web.search.deepseek_api_key = SecretStr("test-key")
    create_book(tmp_path, title="预览", book_id=BOOK)
    store = LibraryStore(cfg.library_path)
    sandbox = MountedFiles(tmp_path)

    async def interrupt(kwargs):
        raise RuntimeError("after fetch")

    provider = Provider([AIMessage(content="", tool_calls=[{
        "id": "fetch", "name": "web_fetch", "args": {"url": "https://example.org/page"}
    }]), interrupt, AIMessage(content="已读")])
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=sandbox)
        agent.tools.get("web_fetch")._transport = httpx.MockTransport(
            lambda _: httpx.Response(200, json={"content": "正文" * 4200 + "END_OF_ORIGINAL"}))
        with pytest.raises(RuntimeError, match="after fetch"):
            await agent.process_direct("查资料", SESSION)
        before = provider.calls[1]["messages"]
        assert before[:len(provider.calls[0]["messages"])] == provider.calls[0]["messages"]
        assert "END_OF_ORIGINAL" not in before[-1].content and "read_file" in before[-1].content
        assert (await agent.inspect_state(SESSION)).values["messages"][-1].content.endswith("END_OF_ORIGINAL")
        await agent.close()

    book = sandbox.book(SESSION)
    book.write("work/research/unrelated.txt", "new", expected_revision=None)
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=MountedFiles(tmp_path))
        assert await agent.resume_direct(SESSION) == "已读"
        assert provider.calls[2]["messages"] == before
        assert [t.name for t in provider.calls[1]["tools"]] == [t.name for t in provider.calls[2]["tools"]]
        await agent.close()


@pytest.mark.asyncio
async def test_feedback_to_second_chapter_survives_question_and_rejects_stale_duplicate(tmp_path):
    first = await create_first(tmp_path, with_research=True)
    cfg = config(tmp_path)
    store = LibraryStore(cfg.library_path)
    book = BookWorkspace(tmp_path, BOOK)
    goal = "续章开始时的目标：能解释等待何时让出执行。"
    book.update_goal(goal, expected_revision=book.read("goal.md")["revision"])
    roadmap = """---
nodes:
  - {id: loop, title: 理解事件循环, intent: 区分等待与执行, notes: []}
  - {id: interleave, title: 任务交替, intent: 对比任务切换顺序, notes: []}
  - {id: future, title: 远期主题, intent: 研究无关的网络协议, notes: []}
---
"""
    book.write("roadmap.md", roadmap, expected_revision=book.read("roadmap.md")["revision"])

    def continuation_input(kwargs):
        messages = kwargs["messages"]
        texts = [str(message.content) for message in messages]
        assert all("写第一章" not in text for text in texts)
        assert not any(call["args"].get("path", "").startswith("/workspace/work/chapters/01/")
                       for message in messages if isinstance(message, AIMessage) for call in message.tool_calls)
        attached, = [text for text in texts if "<learning_feedback " in text]
        assert goal in attached and "参考反馈新增一章" in attached
        assert "研究无关的网络协议" not in attached
        assert "任务交替" in attached and "理解基本调度" in attached and "并发" in attached
        assert '"event_count":1' in attached and '"evaluation":"incorrect"' in attached
        return messages

    async with open_checkpointer(cfg.checkpoint_path) as saver:
        provider = Provider([ask()])
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=MountedFiles(tmp_path), user_input=True)
        runtime = AgentRuntime(agent)
        async with client_for(create_app(config=cfg, runtime=runtime)) as client:
            body = await append_body(client, first)
            assert (await client.post(URL + "/turns", json=body)).status_code == 202
            await runtime.active_turn.wait()
            assert runtime.active_turn.status == "waiting", runtime.active_turn.error
            question_id = (await client.get(URL + "/execution")).json()["pending_question"]["request_id"]
            assert len(provider.calls) == 1
            assert all("ONLY_ON_DEMAND" not in str(m.content) for m in continuation_input(provider.calls[0]))
            assert (await store.get_book_catalog(BOOK))["book_revision"] == 1
            await store.append_learning_events(BOOK, batch(event(first)))
            book.update_goal("续章开始后外部改写的目标", expected_revision=book.read("goal.md")["revision"])
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        async def retrieve_research(kwargs):
            messages = continuation_input(kwargs)
            ask_call, = [call for message in messages if isinstance(message, AIMessage) for call in message.tool_calls if call["name"] == "ask_user"]
            assert any(getattr(message, "tool_call_id", None) == ask_call["id"] for message in messages)
            assert all("续章开始后外部改写的目标" not in str(message.content) for message in messages)
            assert all("ONLY_ON_DEMAND" not in str(m.content) for m in messages)
            assert "read_prior_research" not in {tool.name for tool in kwargs["tools"]}
            return AIMessage(content="", tool_calls=[{
                "id": "list-prior", "name": "list_dir", "args": {"path": "/workspace/work/research/web_search"},
            }])

        async def read_research(kwargs):
            result, = [m for m in kwargs["messages"] if getattr(m, "tool_call_id", None) == "list-prior"]
            assert result.content.startswith("[file] web-first-lookup-")
            saved = result.content.removeprefix("[file] ")
            assert "ONLY_ON_DEMAND" not in result.content
            return AIMessage(content="", tool_calls=[{
                "id": "read-prior", "name": "read_file", "args": {"path": "/workspace/work/research/web_search/" + saved},
            }])

        async def author(kwargs):
            messages = continuation_input(kwargs)
            assert any("ONLY_ON_DEMAND" in str(m.content) and getattr(m, "tool_call_id", None) == "read-prior" for m in messages)
            second = chapter_sources("02", "对比两个任务如何交替")
            second["/workspace/notes/await.md"] = "此前第 1 章第 1 版作答提示对等待时的任务交替还有疑问，加入对比例子。"
            return write_sources(second)

        provider = Provider([retrieve_research, read_research, author, AIMessage(content="第二章补上了任务交替对比。")])
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=MountedFiles(tmp_path), user_input=True)
        runtime = AgentRuntime(agent)
        async with client_for(create_app(config=cfg, runtime=runtime)) as client:
            assert (await client.post(URL + f"/questions/{question_id}/answer", json={"answers": ANSWERS})).status_code == 200
            assert not provider.calls
            assert (await client.post(URL + "/turns", json={"resume": True, "resume_question_id": question_id})).status_code == 202
            await runtime.active_turn.wait()
            assert runtime.active_turn.status == "completed", runtime.active_turn.error
            final = (await client.get(URL)).json()
            assert final["book_revision"] == 2 and len(final["chapters"]) == 2 and final["chapters"][0] == first
            checkpoint = await agent.inspect_state(SESSION)
            assert any(message.content == "写第一章" for message in checkpoint.values["messages"])
            assert any(call["args"].get("path", "").startswith("/workspace/work/chapters/01/")
                       for message in checkpoint.values["messages"] if isinstance(message, AIMessage) for call in message.tool_calls)
            added = final["chapters"][1]
            assert added["version"] == 1 and added["title"] == "对比两个任务如何交替"
            assert (await client.get(URL + "/chapters/" + added["chapter_id"])).status_code == 200
            assert "任务交替" in (await client.get(URL + "/files", params={"path": "notes/await.md"})).json()["content"]
            assert (await client.post(URL + "/turns", json=body)).status_code == 409


@pytest.mark.asyncio
async def test_dirty_previous_chapter_never_starts_model(tmp_path):
    first = await create_first(tmp_path)
    cfg = config(tmp_path)
    store = LibraryStore(cfg.library_path)
    book = BookWorkspace(tmp_path, BOOK)
    path = "work/chapters/01/components/explanation.json"
    previous = book.read(path)
    book.write(path, json.dumps({"type": "RichText", "props": {"content": "用户未保存的修改"}, "children": []}), expected_revision=previous["revision"])
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        provider = Provider()
        sandbox = MountedFiles(tmp_path)
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=sandbox, user_input=True)
        runtime = AgentRuntime(agent)
        async with client_for(create_app(config=cfg, runtime=runtime)) as client:
            denied = await client.post(URL + "/turns", json=await append_body(client, first))
            assert denied.status_code == 409 and denied.json()["detail"]["code"] == "working_copy_changed"
            assert runtime.active_turn is None and not provider.calls and sandbox.prepares == 0
            assert (await store.get_book_catalog(BOOK))["book_revision"] == 1
