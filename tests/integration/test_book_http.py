import asyncio
import copy
import sqlite3
from contextlib import asynccontextmanager

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from chapterflow.api.app import create_app
from chapterflow.config import Config
from chapterflow.livingbook.workspace import BookWorkspace, create_book
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer
from tests.integration.test_book_completion import CompletionSandbox, Provider, make
from tests.unit.livingbook.test_learning_events import batch, event, published


def config(root):
    return Config(storage={"root": str(root)}, agents={"defaults": {"workspace": str(root / "harness")}},
                  providers={"openrouter": {"api_key": ""}, "deepseek": {"api_key": ""}}, _env_file=None)


class HttpBookSandbox(CompletionSandbox):
    """Keep model/files controlled while resolving the actual HTTP-created book."""

    def __init__(self, root):
        super().__init__()
        self.root = root

    def book(self, session):
        return BookWorkspace(self.root, session.removeprefix("livingbook:")) if session.startswith("livingbook:") else None


@asynccontextmanager
async def client_for(app):
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            yield client


@pytest.mark.asyncio
async def test_storage_without_model_and_restart_partial_workspace_availability(tmp_path):
    cfg = config(tmp_path)
    app = create_app(config=cfg)
    async with client_for(app) as client:
        response = await client.post("/books", json={"title": "异步", "goal": "学会异步"})
        assert response.status_code == 201
        book = response.json()
        book_id = book["book_id"]
        assert book["chapters"] == [] and book["session_key"] == f"livingbook:{book_id}"
        assert (await client.get(f"/books/{book_id}/messages")).json()["messages"] == []
        assert (await client.post(f"/books/{book_id}/turns", json={"message": "生成"})).status_code == 503
        assert (await client.get(f"/books/{book_id}/files", params={"path": "../state"})).status_code == 422
        assert (await client.get("/books/unknown")).status_code == 404
        assert (await client.post("/books", json={"title": " ", "goal": "x"})).status_code == 422
        title_only = await client.post("/books", json={"title": "只有书名"})
        assert title_only.status_code == 201
        assert "尚未明确学习目标" in title_only.json()["goal"]
        saved = await client.patch(f"/books/{book_id}/goal", json={"content": "改目标", "expected_revision": book["goal_revision"]})
        assert saved.status_code == 200
        assert (await client.patch(f"/books/{book_id}/goal", json={"content": "旧请求", "expected_revision": book["goal_revision"]})).status_code == 409
        source, chapter = await published(app.state.library)
        base = f"/books/{source['book_id']}"
        assert (await client.post(base + "/events", json=batch(event(chapter, chapter_version=2**63)))).status_code == 422
        assert (await client.get(base + "/events", params={"after": 2**63})).status_code == 422
        assert (await client.get(base + f"/chapters/{chapter['chapter_id']}", params={"version": 2**63})).status_code == 422
        submission = batch(event(chapter))
        assert (await client.post(base + "/events", json=submission)).json()["inserted_count"] == 1
        assert (await client.post(base + "/events", json=submission)).json()["replayed"]
        changed = copy.deepcopy(submission)
        changed["events"][0]["payload"] = {"selected": ["b"]}
        assert (await client.post(base + "/events", json=changed)).status_code == 409
        assert (await client.post(base + "/events", json=batch(event(chapter, interaction_id="unknown")))).status_code == 422
        (tmp_path / "books" / book_id / "roadmap.md").write_text("broken", encoding="utf-8")
        assert (await client.get("/books")).status_code == 200
        assert (await client.get(f"/books/{book_id}")).json()["warnings"]
    async with client_for(create_app(config=cfg)) as client:
        view = (await client.get(f"/books/{book_id}")).json()
        assert view["goal"] == "改目标"
        assert (await client.get(f"/books/{source['book_id']}/chapters/{chapter['chapter_id']}")).status_code == 200
        assert len((await client.get(f"/books/{source['book_id']}/events")).json()["events"]) == 1
        assert (await client.get(f"/books/{source['book_id']}" )).json()["warnings"]
        assert (await client.get("/health")).status_code == 503


@pytest.mark.asyncio
async def test_existing_manifest_registered_without_reading_broken_roadmap(tmp_path):
    old = create_book(tmp_path, title="旧书", goal="旧目标")
    (tmp_path / "books" / old["book_id"] / "roadmap.md").write_text("bad", encoding="utf-8")
    async with client_for(create_app(config=config(tmp_path))) as client:
        shelf = (await client.get("/books")).json()
        assert shelf["books"][0]["book_id"] == old["book_id"]
        assert (await client.get(f"/books/{old['book_id']}" )).json()["book_revision"] == 0


@pytest.mark.asyncio
async def test_interrupted_registration_is_recovered_and_bad_manifest_is_isolated(tmp_path, monkeypatch):
    app = create_app(config=config(tmp_path))
    async with client_for(app) as client:
        original = app.state.library.ensure_book

        async def fail(_):
            raise sqlite3.OperationalError("private disk details")

        monkeypatch.setattr(app.state.library, "ensure_book", fail)
        response = await client.post("/books", json={"title": "可恢复", "goal": "保留"})
        assert response.status_code == 503 and "private" not in response.text
        monkeypatch.setattr(app.state.library, "ensure_book", original)
        shelf = (await client.get("/books")).json()
        assert len(shelf["books"]) == 1
        book_id = shelf["books"][0]["book_id"]
        assert (await client.get(f"/books/{book_id}")).json()["goal"] == "保留"
        (tmp_path / "state" / book_id / "manifest.json").write_text("bad", encoding="utf-8")
        good = (await client.post("/books", json={"title": "正常", "goal": "正常"})).json()
        shelf = (await client.get("/books")).json()
        assert len(shelf["books"]) == 2 and shelf["warnings"]
        assert (await client.get(f"/books/{book_id}")).json()["warnings"]
        assert (await client.get(f"/books/{good['book_id']}" )).json()["goal"] == "正常"


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [
    "nodes:\n  - &node\n    id: a\n    title: A\n    intent: B\n    notes: []\n    extra: *node",
    "nodes: " + "[" * 1500 + "0" + "]" * 1500,
], ids=["alias", "depth"])
async def test_recursive_or_deep_yaml_cannot_break_book_http(tmp_path, body):
    book = create_book(tmp_path, title="坏路线", goal="目标")
    (tmp_path / "books" / book["book_id"] / "roadmap.md").write_text(f"---\n{body}\n---\n", encoding="utf-8")
    async with client_for(create_app(config=config(tmp_path))) as client:
        response = await client.get(f"/books/{book['book_id']}")
        assert response.status_code == 200
        # Alias metadata is not part of the public node contract; deep malformed
        # input may instead be reported as a damaged roadmap.
        assert response.json()["nodes"] == [{"id": "a", "title": "A", "intent": "B", "notes": []}] or response.json()["warnings"]


@pytest.mark.asyncio
async def test_turns_share_runtime_goal_cancellation_and_message_filtering(tmp_path):
    entered = asyncio.Event()

    async def blocked(_):
        entered.set()
        await asyncio.Event().wait()

    provider = Provider([AIMessage(content="先了解目标"), AIMessage(content="书已保存"), blocked])
    agent, store, sandbox, _ = await make(tmp_path, provider=provider, sandbox=HttpBookSandbox(tmp_path))
    runtime = AgentRuntime(agent)
    app = create_app(runtime=runtime, config=config(tmp_path))
    async with client_for(app) as client:
        created = await client.post("/books", json={"title": "学习异步", "goal": "原目标"})
        assert created.status_code == 201
        manifest = created.json()
        sandbox.session = manifest["session_key"]
        url = f"/books/{manifest['book_id']}"
        assert (await client.post(url + "/turns", json={"message": "聊聊", "session_key": "bad"})).status_code == 422
        first = (await client.post(url + "/turns", json={"message": "聊聊"})).json()
        await runtime.active_turn.wait()
        assert (await client.get(first["result_url"])).json()["status"] == "completed"
        generated = await client.post(url + "/turns", json={"message": "生成", "required_output": "book"})
        assert generated.status_code == 202
        await runtime.active_turn.wait()
        assert runtime.active_turn.status == "completed"
        assert "event: turn_finished" in (await client.get(generated.json()["events_url"])).text
        assert (await client.get(url)).json()["book_revision"] == 1
        chapter = (await client.get(url)).json()["chapters"][0]
        package = await client.get(url + f"/chapters/{chapter['chapter_id']}")
        assert package.status_code == 200 and package.json()["title"] == "事件循环"
        feedback = event(chapter, type="chapter_feedback_submitted", payload={"difficulty": "hard"})
        del feedback["interaction_id"], feedback["attempt"]
        assert (await client.post(url + "/events", json=batch(feedback))).json()["inserted_count"] == 1
        await agent.graph.aupdate_state(agent._run_config(sandbox.session), {"messages": [
            HumanMessage(content="private", additional_kwargs={"chapterflow_internal": "book_validation"}),
            AIMessage(content="candidate", additional_kwargs={"chapterflow_internal": "completion_candidate"}),
            ToolMessage(content="tool private", tool_call_id="x")]})
        messages = (await client.get(url + "/messages")).json()["messages"]
        assert [item["content"] for item in messages] == ["聊聊", "先了解目标", "生成", "书已保存"]
        page = (await client.get(url + "/messages", params={"limit": 2})).json()
        assert [item["content"] for item in page["messages"]] == ["生成", "书已保存"]
        previous = (await client.get(url + "/messages", params={"before_message_id": page["next_before"]})).json()
        assert len(previous["messages"]) == 2
        # Clear the synthetic pending checkpoint before starting a real cancellable turn.
        await agent.graph.aupdate_state(agent._run_config(sandbox.session), {"completion_status": "complete"}, as_node="complete")
        running = await client.post("/turns", json={"message": "继续", "session_key": sandbox.session})
        assert running.status_code == 202
        await entered.wait()
        goal = (await client.get(url)).json()
        change = {"content": "新目标", "expected_revision": goal["goal_revision"]}
        assert (await client.patch(url + "/goal", json=change)).status_code == 409
        assert (await client.post(url + "/turns", json={"message": "冲突"})).status_code == 409
        # Explicit cancellation closes checkpoint work before changing the goal.
        changed = await client.patch(url + "/goal", json={**change, "cancel_active": True})
        assert runtime.active_turn.status == "cancelled"
        assert changed.status_code == 200
        assert BookWorkspace(tmp_path, manifest["book_id"]).read("goal.md")["content"] == "新目标"
        assert not (await client.get(url + "/execution")).json()["pending"]
        assert (await store.get_book_catalog(manifest["book_id"]))["book_revision"] == 1


@pytest.mark.asyncio
async def test_sqlite_restart_retains_messages_and_pending_delivery_until_explicit_resume(tmp_path):
    cfg = config(tmp_path)
    create_book(tmp_path, title="学习异步", goal="目标", book_id="1" * 32)
    url = "/books/" + "1" * 32

    async def fail_model(_):
        raise RuntimeError("simulated process interruption")

    async with open_checkpointer(cfg.checkpoint_path) as saver:
        agent, _, _, _ = await make(tmp_path, saver=saver, provider=Provider([fail_model]))
        runtime = AgentRuntime(agent)
        async with client_for(create_app(runtime=runtime, config=cfg)) as client:
            started = await client.post(url + "/turns", json={"message": "生成", "required_output": "book"})
            assert started.status_code == 202
            await runtime.active_turn.wait()
            assert runtime.active_turn.status == "failed"
            assert (await client.get(url + "/execution")).json()["pending"]
    # Opening storage alone must neither replay the input nor run the model.
    async with client_for(create_app(config=cfg)) as client:
        messages = (await client.get(url + "/messages")).json()["messages"]
        assert [m["content"] for m in messages] == ["生成"]
        execution = (await client.get(url + "/execution")).json()
        assert execution["pending"] and not execution["can_resume"] and execution["turn"] is None
        goal = (await client.get(url)).json()
        assert (await client.patch(url + "/goal", json={"content": "改", "expected_revision": goal["goal_revision"], "cancel_active": True})).status_code == 409
        assert (await client.get(url)).json()["goal"] == "目标"
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        agent, _, _, provider = await make(tmp_path, saver=saver)
        runtime = AgentRuntime(agent)
        async with client_for(create_app(runtime=runtime, config=cfg)) as client:
            assert (await client.get(url + "/execution")).json()["can_resume"]
            assert (await client.post("/turns", json={"session_key": "livingbook:" + "1" * 32, "message": "新话"})).status_code == 409
            assert (await client.post(url + "/turns", json={"resume": True, "required_output": "book"})).status_code == 422
            resumed = await client.post(url + "/turns", json={"resume": True})
            assert resumed.status_code == 202
            await runtime.active_turn.wait()
            assert runtime.active_turn.status == "completed"
            assert "<required_output>book</required_output>" in str(provider.calls[0]["messages"])
            assert (await client.get(url)).json()["book_revision"] == 1
            assert (await client.post(url + "/turns", json={"resume": True})).status_code == 422
            all_messages = (await client.get(url + "/messages")).json()["messages"]
            assert [m["content"] for m in all_messages] == ["生成", "完成"]
            assert all_messages[0]["message_id"] == messages[0]["message_id"]


@pytest.mark.asyncio
async def test_goal_of_another_book_never_cancels_active_turn_and_guard_covers_both_entries(tmp_path):
    entered = asyncio.Event()

    async def block(_):
        entered.set()
        await asyncio.Event().wait()

    agent, _, _, _ = await make(tmp_path, provider=Provider([block]))
    for digit in ("1", "2"):
        create_book(tmp_path, title=digit, goal="原", book_id=digit * 32)
    runtime = AgentRuntime(agent)
    async with client_for(create_app(runtime=runtime, config=config(tmp_path))) as client:
        first, second = "/books/" + "1" * 32, "/books/" + "2" * 32
        async with agent.session_guard.hold("livingbook:" + "1" * 32):
            assert (await client.post(first + "/turns", json={"message": "新"})).status_code == 409
            assert (await client.post("/turns", json={"session_key": "livingbook:" + "1" * 32, "message": "新"})).status_code == 409
        started = await client.post(first + "/turns", json={"message": "等待"})
        await entered.wait()
        goal = (await client.get(second)).json()
        changed = await client.patch(second + "/goal", json={"content": "其他书的新目标", "expected_revision": goal["goal_revision"], "cancel_active": True})
        assert changed.status_code == 200 and runtime.active_turn.status == "running"
        assert (await client.post(second + "/turns", json={"message": "冲突"})).status_code == 409
        assert (await client.post(started.json()["cancel_url"])).status_code == 200
