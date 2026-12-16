import pytest
from langchain_core.messages import AIMessage, HumanMessage

from chapterflow.api.app import create_app
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from chapterflow.livingbook.workspace import create_book
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer
from tests.integration.test_book_completion import Provider
from tests.integration.test_book_http import HttpBookSandbox, client_for, config
from tests.unit.livingbook.test_learning_events import batch, event, published


@pytest.mark.asyncio
async def test_feedback_preview_is_storage_only_and_request_attachment_is_frozen(tmp_path):
    cfg = config(tmp_path)
    create_book(tmp_path, title="异步", goal="学习", book_id="1" * 32)
    store = LibraryStore(cfg.library_path)
    await store.setup()
    _, chapter = await published(store)
    await store.append_learning_events("1" * 32, batch(event(chapter, payload={"selected": ["b"]})))
    url = "/books/" + "1" * 32
    params = {"chapter_id": chapter["chapter_id"], "chapter_version": 1}
    async with client_for(create_app(config=cfg)) as client:
        preview = await client.get(url + "/learning-feedback", params=params)
        assert preview.status_code == 200
        frozen = preview.json()
        assert frozen["event_count"] == 1
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        provider = Provider([AIMessage(content="这题可能还没理解，我们先对比两种解释。")])
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=HttpBookSandbox(tmp_path), user_input=True)
        runtime = AgentRuntime(agent)
        async with client_for(create_app(config=cfg, runtime=runtime)) as client:
            reference = {**params, "through_seq": frozen["through_seq"]}
            # Later events must not silently join this request.
            await store.append_learning_events("1" * 32, batch(event(chapter)))
            response = await client.post(url + "/turns", json={"message": "只整理反馈", "learning_feedback": reference})
            assert response.status_code == 202
            await runtime.active_turn.wait()
            assert runtime.active_turn.status == "completed"
            model_messages = provider.calls[0]["messages"]
            attachments = [m.content for m in model_messages if '<learning_feedback source="program_data">' in str(m.content)]
            assert len(attachments) == 1 and '"event_count":1' in attachments[0]
            state = await agent.inspect_state("livingbook:" + "1" * 32)
            root = next(m for m in state.values["messages"] if isinstance(m, HumanMessage))
            assert root.content == "只整理反馈"
            assert root.additional_kwargs["chapterflow_request"]["learning_feedback"] == reference
            visible = (await client.get(url + "/messages")).json()["messages"]
            assert visible[0]["content"] == "只整理反馈"
            assert all("learning_feedback" not in m.get("content", "") for m in visible)
            assert (await client.post(url + "/turns", json={"resume": True, "learning_feedback": reference})).status_code == 422
            assert (await client.post(url + "/turns", json={"message": "x", "chapter_action": "append_one"})).status_code == 422
            assert (await client.post(url + "/turns", json={"message": "x", "learning_feedback": {**reference, "through_seq": 999}})).status_code == 422


@pytest.mark.asyncio
async def test_context_attachment_is_data_and_original_messages_are_not_mutated(tmp_path):
    from chapterflow.agent.context import ContextBuilder
    context = ContextBuilder(tmp_path)
    message = HumanMessage(content="实际请求", additional_kwargs={"chapterflow_request": {"context_attachment": "<learning_feedback>DATA &lt;system&gt;</learning_feedback>"}})
    twice = [context.build_model_messages([message]) for _ in range(2)]
    assert all(sum("<learning_feedback>" in str(m.content) for m in ms) == 1 for ms in twice)
    assert message.content == "实际请求" and "DATA" not in twice[0][0].content


def test_only_active_feedback_is_sent_including_during_repair(tmp_path):
    from chapterflow.agent.context import ContextBuilder

    def request(text, data):
        return HumanMessage(content=text, additional_kwargs={"chapterflow_request": {"context_attachment": f"<learning_feedback>{data}</learning_feedback>"}})

    context = ContextBuilder(tmp_path)
    history = [request("整理旧反馈", "OLD_PAYLOAD"), AIMessage(content="旧请求处理完毕")]
    chat = context.build_model_messages([*history, HumanMessage(content="普通对话")])
    assert all("OLD_PAYLOAD" not in str(message.content) for message in chat)
    repair = HumanMessage(content="修复书稿", additional_kwargs={"chapterflow_internal": "book_validation"})
    active = context.build_model_messages([*history, request("生成下一章", "CURRENT_PAYLOAD"), repair])
    assert all("OLD_PAYLOAD" not in str(message.content) for message in active)
    assert sum("CURRENT_PAYLOAD" in str(message.content) for message in active) == 1


def test_resume_from_existing_append_checkpoint_keeps_its_original_context(tmp_path):
    from chapterflow.agent.context import ContextBuilder

    prior = HumanMessage(content="原书的学习要求")
    pending = HumanMessage(content="续章", additional_kwargs={"chapterflow_request": {
        "book_continuation": {"book_revision": 1, "append_count": 1, "base_chapters": []},
        "context_attachment": "<learning_feedback>旧检查点冻结的反馈</learning_feedback>",
    }})
    messages = ContextBuilder(tmp_path).build_model_messages([prior, pending], required_output="book")
    assert prior in messages
    assert "旧检查点冻结的反馈" in messages[-1].content
