import pytest
from langchain_core.messages import AIMessage, HumanMessage

from chapterflow.api.app import create_app
from chapterflow.livingbook.database import LibraryStore
from chapterflow.livingbook.workspace import create_book
from tests.integration.test_book_http import client_for, config
from tests.unit.livingbook.test_learning_events import batch, event, published


@pytest.mark.asyncio
async def test_retired_feedback_endpoint_preserves_historical_events(tmp_path):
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
        assert preview.status_code == 410
        assert (await client.get(url + "/events")).json()["events"]
        assert (await client.post(url + "/turns", json={
            "message": "整理旧反馈", "learning_feedback": {**params, "through_seq": 1},
        })).status_code == 422


@pytest.mark.asyncio
async def test_context_attachment_is_data_and_original_messages_are_not_mutated(tmp_path):
    from chapterflow.agent.context import ContextBuilder
    context = ContextBuilder(tmp_path)
    message = HumanMessage(content="实际请求", additional_kwargs={"chapterflow_request": {"context_attachment": "<learning_feedback>DATA &lt;system&gt;</learning_feedback>"}})
    twice = [context.build_model_messages([message]) for _ in range(2)]
    assert all(sum("<learning_feedback>" in str(m.content) for m in ms) == 0 for ms in twice)
    assert message.content == "实际请求" and "DATA" not in twice[0][0].content


def test_legacy_feedback_is_excluded_including_during_repair(tmp_path):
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
    assert sum("CURRENT_PAYLOAD" in str(message.content) for message in active) == 0


def test_resume_from_existing_append_keeps_conversation_without_feedback(tmp_path):
    from chapterflow.agent.context import ContextBuilder

    prior = HumanMessage(content="原书的学习要求")
    pending = HumanMessage(content="续章", additional_kwargs={"chapterflow_request": {
        "book_continuation": {"book_revision": 1, "append_count": 1, "base_chapters": []},
        "context_attachment": "<learning_feedback>旧检查点冻结的反馈</learning_feedback>",
    }})
    messages = ContextBuilder(tmp_path).build_model_messages([prior, pending], required_output="book")
    assert prior in messages
    assert "旧检查点冻结的反馈" not in messages[-1].content
