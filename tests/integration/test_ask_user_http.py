import pytest
from langchain_core.messages import AIMessage

from chapterflow.api.app import create_app
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from chapterflow.livingbook.workspace import create_book
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer
from tests.integration.test_ask_user import ANSWERS, ask
from tests.integration.test_book_completion import Provider
from tests.integration.test_book_http import HttpBookSandbox, client_for, config


@pytest.mark.asyncio
async def test_http_question_recovery_without_model_save_history_and_explicit_resume(tmp_path):
    cfg = config(tmp_path)
    bid = "1" * 32
    create_book(tmp_path, title="异步", goal="学习", book_id=bid)
    store = LibraryStore(cfg.library_path)
    await store.setup()
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        provider = Provider([ask(), AIMessage(content="其他书聊聊")])
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=HttpBookSandbox(tmp_path), user_input=True)
        runtime = AgentRuntime(agent)
        async with client_for(create_app(config=cfg, runtime=runtime)) as client:
            url = f"/books/{bid}"
            started = await client.post(url + "/turns", json={"message": "生成", "required_output": "book"})
            assert started.status_code == 202
            await runtime.active_turn.wait()
            assert runtime.active_turn.status == "waiting"
            view = (await client.get(url + "/execution")).json()
            assert view["pending"] and not view["can_resume"]
            rid = view["pending_question"]["request_id"]
            assert (await client.post(url + "/turns", json={"resume": True})).status_code == 409
            assert (await client.post(url + "/turns", json={"message": "新任务"})).status_code == 409
            goal = (await client.get(url)).json()
            assert (await client.patch(url + "/goal", json={"content": "改", "expected_revision": goal["goal_revision"]})).status_code == 409
            other = (await client.post("/books", json={"title": "另一本", "goal": "自由聊聊"})).json()
            assert (await client.post(f"/books/{other['book_id']}/turns", json={"message": "聊聊"})).status_code == 202
            await runtime.active_turn.wait()
            assert runtime.active_turn.status == "completed"
            # Legacy generic HTTP sessions have no book question UI/answer route.
            agent.provider = Provider([AIMessage(content="普通对话")])
            assert (await client.post("/turns", json={"session_key": "api:legacy", "message": "你好"})).status_code == 202
            await runtime.active_turn.wait()
            assert "ask_user" not in {tool.name for tool in agent.provider.calls[-1]["tools"]}
            assert (await client.get(url)).json()["book_revision"] == 0
    async with client_for(create_app(config=cfg)) as client:
        url = f"/books/{bid}"
        execution = (await client.get(url + "/execution")).json()
        assert execution["pending_question"]["request_id"] == rid and execution["turn"] is None
        card = (await client.get(url + "/messages")).json()["messages"][-1]
        assert card["kind"] == "question" and card["status"] == "waiting"
        assert (await client.post(url + f"/questions/{rid}/answer", json={"answers": {"bad": {"answers": ["x"]}}})).status_code == 422
        saved = await client.post(url + f"/questions/{rid}/answer", json={"answers": ANSWERS})
        assert saved.status_code == 200 and not saved.json()["replayed"]
        assert (await client.post(url + f"/questions/{rid}/answer", json={"answers": ANSWERS})).json()["replayed"]
        view = (await client.get(url + "/execution")).json()
        assert view["pending"] and not view["can_resume"] and view["pending_question"] is None
        card = (await client.get(url + "/messages")).json()["messages"][-1]
        assert card["status"] == "answered" and card["answers"] == ANSWERS
        assert (await client.post(f"/books/{other['book_id']}/questions/{rid}/answer", json={"answers": ANSWERS})).status_code == 409


@pytest.mark.asyncio
async def test_goal_change_cancels_waiting_question_and_cancel_is_idempotent(tmp_path):
    cfg = config(tmp_path)
    bid = "1" * 32
    create_book(tmp_path, title="异步", goal="学习", book_id=bid)
    store = LibraryStore(cfg.library_path)
    await store.setup()
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        agent = make_livingbook_agent(cfg, Provider([ask()]), saver, store, sandbox=HttpBookSandbox(tmp_path), user_input=True)
        runtime = AgentRuntime(agent)
        async with client_for(create_app(config=cfg, runtime=runtime)) as client:
            url = f"/books/{bid}"
            await client.post(url + "/turns", json={"message": "聊聊"})
            await runtime.active_turn.wait()
            rid = (await client.get(url + "/execution")).json()["pending_question"]["request_id"]
            goal = (await client.get(url)).json()
            # A stale editor must not cancel a newer waiting task as a side effect.
            assert (await client.patch(url + "/goal", json={"content": "过期编辑", "expected_revision": "0" * 64, "cancel_active": True})).status_code == 409
            assert (await client.get(url + "/execution")).json()["pending_question"]["request_id"] == rid
            assert (await client.patch(url + "/goal", json={"content": "新目标", "expected_revision": goal["goal_revision"], "cancel_active": True})).status_code == 200
            assert not (await client.get(url + "/execution")).json()["pending"]
            assert (await client.post(url + f"/questions/{rid}/answer", json={"answers": ANSWERS})).status_code == 409
            assert (await client.post(url + f"/questions/{rid}/cancel")).json()["cancelled"]
            cards = (await client.get(url + "/messages")).json()["messages"]
            assert next(c for c in cards if c.get("kind") == "question")["status"] == "cancelled"


@pytest.mark.asyncio
async def test_chained_resume_is_bound_to_the_answered_question_under_server_lock(tmp_path):
    cfg = config(tmp_path)
    bid = "1" * 32
    create_book(tmp_path, title="异步", goal="学习", book_id=bid)
    store = LibraryStore(cfg.library_path)
    await store.setup()
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        provider = Provider([ask(), ask([{**ask().tool_calls[0], "id": "ask-2"}]), AIMessage(content="完成")])
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=HttpBookSandbox(tmp_path), user_input=True)
        runtime = AgentRuntime(agent)
        async with client_for(create_app(config=cfg, runtime=runtime)) as client:
            url = f"/books/{bid}"
            await client.post(url + "/turns", json={"message": "聊聊"})
            await runtime.active_turn.wait()
            first = (await client.get(url + "/execution")).json()["pending_question"]["request_id"]
            await client.post(url + f"/questions/{first}/answer", json={"answers": ANSWERS})
            assert (await client.post(url + "/turns", json={"resume": True, "resume_question_id": first})).status_code == 202
            await runtime.active_turn.wait()
            second = (await client.get(url + "/execution")).json()["pending_question"]["request_id"]
            await client.post(url + f"/questions/{second}/answer", json={"answers": ANSWERS})
            # Tab A's delayed continuation must not resume Tab B's later answer.
            assert (await client.post(url + "/turns", json={"resume": True, "resume_question_id": first})).status_code == 409
            assert len(provider.calls) == 2
            assert (await client.post(url + "/turns", json={"resume": True, "resume_question_id": second})).status_code == 202
            await runtime.active_turn.wait()
            assert runtime.active_turn.status == "completed" and len(provider.calls) == 3
