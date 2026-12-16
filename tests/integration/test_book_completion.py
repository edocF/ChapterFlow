import asyncio
import copy

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

from chapterflow.config.schema import Config
from chapterflow.errors import UserFacingError
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer
from tests.fakes.book_sources import SourceSandbox


class CompletionSandbox(SourceSandbox):
    def __init__(self, data=None):
        super().__init__(data)
        self.binding = None
        self.prepares = 0

    async def prepare(self, session, binding):
        self.prepares += 1
        self.binding = {"id": "sandbox"}
        return self.binding

    def is_prepared(self, binding):
        return self.binding is not None and binding == self.binding

    async def close(self):
        pass


class Provider:
    def __init__(self, replies=None):
        self.replies = iter(replies or [AIMessage(content="完成")])
        self.calls = []

    def get_default_model(self):
        return "offline"

    async def chat(self, **kwargs):
        self.calls.append(kwargs)
        reply = next(self.replies)
        return await reply(kwargs) if callable(reply) else reply


async def make(tmp_path, sandbox=None, provider=None, saver=None, max_iterations=8):
    config = Config(storage={"root": str(tmp_path)}, agents={"defaults": {
        "workspace": str(tmp_path / "harness"), "max_tool_iterations": max_iterations}}, _env_file=None)
    store = LibraryStore(config.library_path)
    await store.setup()
    sandbox = sandbox or CompletionSandbox()
    provider = provider or Provider()
    agent = make_livingbook_agent(config, provider, saver or InMemorySaver(), store, sandbox=sandbox)
    return agent, store, sandbox, provider


@pytest.mark.asyncio
async def test_completed_turn_means_readable_book_is_already_saved(tmp_path):
    agent, store, sandbox, provider = await make(tmp_path)
    runtime = AgentRuntime(agent)
    try:
        turn = runtime.start("生成", sandbox.session, required_output="book")
        await turn.wait()
        assert turn.status == "completed"
        events = [event async for event in turn.events()]
        assert [event.kind for event in events if event.kind.startswith("book_")] == ["book_validating", "book_saving", "book_saved"]
        assert all(event.occurred_at for event in events)
        assert events[-2].kind == "book_saved" and events[-1].kind == "turn_finished"
        catalog = await store.get_book_catalog("1" * 32)
        assert catalog["book_revision"] == 1
        chapter = catalog["chapters"][0]
        assert (await store.get_chapter("1" * 32, chapter["chapter_id"]))["version"] == 1
        assert "<required_output>book</required_output>" in str(provider.calls[0]["messages"])
        assert not agent.tools.has("publish_chapter")
    finally:
        await runtime.close()
        await agent.close()


@pytest.mark.asyncio
async def test_ordinary_chat_and_chat_after_generation_do_not_force_saves(tmp_path):
    agent, store, sandbox, provider = await make(tmp_path, provider=Provider([AIMessage(content="聊聊"), AIMessage(content="完成"), AIMessage(content="解释")]))
    try:
        assert await agent.process_direct("想聊聊", sandbox.session) == "聊聊"
        assert sandbox.prepares == 0
        assert await store.get_book_catalog("1" * 32) is None
        await agent.process_direct("生成", sandbox.session, required_output="book")
        sandbox.files["/workspace/work/book.json"] = "broken by exec"
        assert await agent.process_direct("解释一下", sandbox.session) == "解释"
        assert (await store.get_book_catalog("1" * 32))["book_revision"] == 1
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_invalid_book_feedback_is_internal_and_repair_shares_same_budget(tmp_path):
    sandbox = CompletionSandbox()
    original = sandbox.files.pop("/workspace/work/chapters/01/components/explanation.json")

    async def repair(call):
        reports = [m for m in call["messages"] if isinstance(m, HumanMessage) and m.additional_kwargs.get("chapterflow_internal") == "book_validation"]
        assert reports and "explanation" in str(reports[-1].content)
        sandbox.files["/workspace/work/chapters/01/components/explanation.json"] = original
        return AIMessage(content="已修复")

    agent, store, _, provider = await make(tmp_path, sandbox, Provider([AIMessage(content="完成"), repair]))
    try:
        assert await agent.process_direct("生成", sandbox.session, required_output="book") == "已修复"
        state = await agent.inspect_state(sandbox.session)
        assert state.values["iterations"] == 2
        assert len(provider.calls) == 2
        candidates = [m for m in state.values["messages"] if isinstance(m, AIMessage) and m.additional_kwargs.get("chapterflow_internal") == "completion_candidate"]
        assert len(candidates) == 1
        assert (await store.get_book_catalog("1" * 32))["book_revision"] == 1
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_invalid_book_at_limit_fails_and_does_not_leave_unresumable_pending(tmp_path):
    agent, store, sandbox, _ = await make(tmp_path, CompletionSandbox({}), max_iterations=1)
    runtime = AgentRuntime(agent)
    try:
        turn = runtime.start("生成", sandbox.session, required_output="book")
        await turn.wait()
        assert turn.status == "failed"
        assert await store.get_book_catalog("1" * 32) is None
        state = await agent.inspect_state(sandbox.session)
        assert not state.next
    finally:
        await runtime.close()
        await agent.close()


@pytest.mark.asyncio
async def test_commit_then_crash_before_checkpoint_is_idempotent_on_reopen(tmp_path):
    checkpoint = tmp_path / "checkpoints.sqlite"
    async with open_checkpointer(checkpoint) as saver:
        agent, store, sandbox, _ = await make(tmp_path, saver=saver)
        original = store.save_book

        async def crash(*args, **kwargs):
            await original(*args, **kwargs)
            raise OSError("crash after commit")

        store.save_book = crash
        try:
            with pytest.raises(UserFacingError):
                await agent.process_direct("生成", sandbox.session, required_output="book")
            assert (await agent.inspect_state(sandbox.session)).next == ("complete",)
        finally:
            await agent.close()
    async with open_checkpointer(checkpoint) as saver:
        agent, store, sandbox, provider = await make(tmp_path, saver=saver)
        try:
            assert await agent.resume_direct(sandbox.session) == "完成"
            assert provider.calls == []
            assert (await store.get_book_catalog("1" * 32))["book_revision"] == 1
            assert (await agent.inspect_state(sandbox.session)).values["required_output"] == "book"
        finally:
            await agent.close()


@pytest.mark.asyncio
async def test_cancel_during_model_does_not_save_book(tmp_path):
    entered = asyncio.Event()

    async def wait(call):
        entered.set()
        await asyncio.Event().wait()

    agent, store, sandbox, _ = await make(tmp_path, provider=Provider([wait]))
    runtime = AgentRuntime(agent)
    try:
        turn = runtime.start("生成", sandbox.session, required_output="book")
        await entered.wait()
        assert await runtime.cancel(turn.id)
        assert turn.status == "cancelled"
        assert await store.get_book_catalog("1" * 32) is None
    finally:
        await runtime.close()
        await agent.close()


@pytest.mark.asyncio
async def test_stale_generation_base_survives_resume_and_refuses_new_content(tmp_path):
    agent, store, sandbox, _ = await make(tmp_path)
    try:
        # The completion hook must receive the persisted base, not refresh it during save.
        original = agent.completion.begin
        async def concurrent_save(config):
            base = await original(config)
            from chapterflow.livingbook.sources import assemble_book
            snapshot = await assemble_book(sandbox, config)
            different = copy.deepcopy(snapshot)
            different["chapters"][0]["content"]["title"] = "另一轮的结果"
            await store.save_book("1" * 32, different, expected_revision=0)
            return base
        agent.completion.begin = concurrent_save
        with pytest.raises(UserFacingError, match="version_conflict"):
            await agent.process_direct("生成", sandbox.session, required_output="book")
        assert (await store.get_book_catalog("1" * 32))["chapters"][0]["title"] == "另一轮的结果"
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_http_book_output_uses_existing_turn_and_sse_protocol(tmp_path):
    from chapterflow.livingbook.workspace import create_book

    create_book(tmp_path, title="学习异步", goal="理解异步", book_id="1" * 32)
    from httpx import ASGITransport, AsyncClient

    from chapterflow.api.app import create_app

    agent, store, sandbox, _ = await make(tmp_path)
    runtime = AgentRuntime(agent)
    config = Config(storage={"root": str(tmp_path)}, _env_file=None)
    app = create_app(runtime=runtime, config=config)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            response = await client.post("/turns", json={"session_key": sandbox.session, "message": "生成", "required_output": "book"})
            assert response.status_code == 202
            await runtime.active_turn.wait()
            status = (await client.get(response.json()["result_url"])).json()
            assert status["status"] == "completed"
            assert (await store.get_book_catalog("1" * 32))["book_revision"] == 1
            events = await client.get(response.json()["events_url"])
            assert '"status": "completed"' in events.text
            assert (await client.post("/turns", json={"session_key": sandbox.session, "resume": True, "required_output": "book"})).status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", ['{"type":"RichText","props":{"content":"\\ud800"}}', '[' * 5000 + '0' + ']' * 5000], ids=["surrogate", "depth"])
async def test_unparseable_or_unpersistable_json_returns_feedback_and_can_be_repaired(tmp_path, broken):
    sandbox = CompletionSandbox()
    path = "/workspace/work/chapters/01/components/explanation.json"
    original = sandbox.files[path]
    sandbox.files[path] = broken

    async def repair(call):
        reports = [m for m in call["messages"] if m.additional_kwargs.get("chapterflow_internal") == "book_validation"]
        assert reports and "invalid_json" in str(reports[-1].content)
        sandbox.files[path] = original
        return AIMessage(content="已修复 JSON")

    agent, store, _, provider = await make(tmp_path, sandbox, Provider([AIMessage(content="完成"), repair]))
    try:
        assert await agent.process_direct("生成", sandbox.session, required_output="book") == "已修复 JSON"
        assert len(provider.calls) == 2
        assert (await store.get_book_catalog("1" * 32))["book_revision"] == 1
    finally:
        await agent.close()
