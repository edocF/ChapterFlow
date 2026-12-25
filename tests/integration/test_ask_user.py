import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import ValidationError

from chapterflow.agent.loop import AgentLoop
from chapterflow.agent.tools.ask_user import AnswerInput, AskUserInput, UserInputRequired
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer
from tests.integration.test_book_completion import CompletionSandbox, Provider

QUESTIONS = [{"id": "depth", "header": "深度", "question": "希望学到什么程度？", "options": [
    {"label": "实用（推荐）", "description": "围绕例子"}, {"label": "原理", "description": "深入机制"}]}]
ANSWERS = {"depth": {"answers": ["原理"]}}


def ask(calls=None):
    return AIMessage(content="", tool_calls=calls or [{"name": "ask_user", "id": "ask-1", "args": {"questions": QUESTIONS}}])


def agent_at(path, saver, replies=None):
    provider = Provider(replies or [ask(), AIMessage(content="继续完成")])
    sandbox = CompletionSandbox()
    agent = AgentLoop(provider, path, checkpointer=saver, sandbox=sandbox, user_input=True)
    return agent, provider, sandbox


def test_question_and_answer_validation():
    assert AskUserInput(questions=QUESTIONS).questions[0].id == "depth"
    for invalid in [[], QUESTIONS * 2, [{**QUESTIONS[0], "options": QUESTIONS[0]["options"][:1]}],
                    [{**QUESTIONS[0], "question": " "}], [{**QUESTIONS[0], "id": "Bad Id"}]]:
        with pytest.raises(ValidationError):
            AskUserInput(questions=invalid)
    with pytest.raises(ValidationError):
        AnswerInput(answers={"depth": {"answers": [""]}})


@pytest.mark.asyncio
async def test_wait_save_reopen_resume_without_model_on_save(tmp_path):
    path = tmp_path / "checkpoint.sqlite"
    async with open_checkpointer(path) as saver:
        agent, provider, sandbox = agent_at(tmp_path, saver)
        runtime = AgentRuntime(agent)
        turn = runtime.start("开始", "book")
        await turn.wait()
        assert turn.status == "waiting" and turn.error is None and turn.result is None
        assert turn.done and len(provider.calls) == 1 and sandbox.prepares == 0
        info = await agent.user_input.inspect("book")
        question = info.question
        assert question["questions"] == QUESTIONS
        request_id = question["request_id"]
        assert any(e.kind == "user_input_requested" and e.question == question for e in [e async for e in turn.events()])
        with pytest.raises(Exception, match="answer_required"):
            await agent.resume_direct("book")
        result = await agent.user_input.save("book", request_id, ANSWERS)
        assert result == {"request_id": request_id, "saved": True, "replayed": False}
        assert len(provider.calls) == 1
        info = await agent.user_input.inspect("book")
        assert info.question is None and info.pending and info.snapshot.next == (agent._model_entry_node,)
        assert await agent.user_input.save("book", request_id, ANSWERS) == {**result, "replayed": True}
        with pytest.raises(Exception, match="answer_conflict"):
            await agent.user_input.save("book", request_id, {"depth": {"answers": ["不同答案"]}})
        await runtime.close()
    async with open_checkpointer(path) as saver:
        agent, provider, _ = agent_at(tmp_path, saver, [AIMessage(content="继续完成")])
        assert await agent.resume_direct("book") == "继续完成"
        state = await agent.inspect_state("book")
        receipt = next(m for m in state.values["messages"] if isinstance(m, ToolMessage))
        assert json.loads(receipt.content) == {"answers": ANSWERS}
        assert receipt.tool_call_id == "ask-1" and state.values["thread_model_call_count"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["resume_input", "node_writes"])
@pytest.mark.parametrize("recovery", ["answer_retry", "explicit_resume"])
async def test_answer_crash_recovery_stabilizes_without_model_or_reinject(tmp_path, boundary, recovery):
    path = tmp_path / "checkpoint.sqlite"
    async with open_checkpointer(path) as saver:
        agent, provider, _ = agent_at(tmp_path, saver)
        with pytest.raises(UserInputRequired):
            await agent.process_direct("开始", "book")
        rid = (await agent.user_input.inspect("book")).question["request_id"]
        if boundary == "resume_input":
            original = saver.aput_writes
            async def crash(config, writes, task_id, task_path=""):
                await original(config, writes, task_id, task_path)
                if any(channel == "__resume__" for channel, _ in writes):
                    raise OSError("crash after resume input commit")
            saver.aput_writes = crash
        else:
            original = saver.aput
            async def crash(config, checkpoint, metadata, versions):
                if any(isinstance(m, ToolMessage) and m.name == "ask_user" for m in checkpoint["channel_values"].get("messages", [])):
                    raise OSError("crash before successor checkpoint")
                return await original(config, checkpoint, metadata, versions)
            saver.aput = crash
        with pytest.raises(OSError):
            await agent.user_input.save("book", rid, ANSWERS)
        assert len(provider.calls) == 1
    async with open_checkpointer(path) as saver:
        agent, provider, _ = agent_at(tmp_path, saver, [AIMessage(content="完成")])
        info = await agent.user_input.inspect("book")
        assert info.pending and info.question is None
        with pytest.raises(Exception, match="answer_conflict"):
            await agent.user_input.save("book", rid, {"depth": {"answers": ["改答案"]}})
        if recovery == "explicit_resume":
            assert await agent.resume_direct("book") == "完成"
            assert len(provider.calls) == 1
            return
        assert (await agent.user_input.save("book", rid, ANSWERS))["replayed"]
        assert len(provider.calls) == 0
        assert (await agent.inspect_state("book")).next == (agent._model_entry_node,)
        assert await agent.resume_direct("book") == "完成"
        assert len(provider.calls) == 1


@pytest.mark.asyncio
async def test_required_book_wait_does_not_complete_and_retains_delivery_budget(tmp_path):
    from langgraph.checkpoint.memory import InMemorySaver

    from chapterflow.config.schema import Config
    from chapterflow.livingbook.agent import make_livingbook_agent
    from chapterflow.livingbook.database import LibraryStore

    config = Config(storage={"root": str(tmp_path)}, agents={"defaults": {
        "workspace": str(tmp_path / "harness"), "max_tool_iterations": 8}}, _env_file=None)
    store = LibraryStore(config.library_path)
    await store.setup()
    sandbox = CompletionSandbox()
    provider = Provider([ask(), AIMessage(content="完成")])
    agent = make_livingbook_agent(config, provider, InMemorySaver(), store, sandbox=sandbox, user_input=True)
    runtime = AgentRuntime(agent)
    turn = runtime.start("生成", sandbox.session, required_output="book")
    await turn.wait()
    assert turn.status == "waiting"
    info = await agent.user_input.inspect(sandbox.session)
    assert info.snapshot.values["required_output"] == "book" and info.snapshot.values["thread_model_call_count"] == 1
    assert await store.get_book_catalog("1" * 32) is None
    await agent.user_input.save(sandbox.session, info.question["request_id"], ANSWERS)
    resumed = runtime.start(None, sandbox.session, resume=True)
    await resumed.wait()
    assert resumed.status == "completed" and (await store.get_book_catalog("1" * 32))["book_revision"] == 1
    assert (await agent.inspect_state(sandbox.session)).values["thread_model_call_count"] == 2


@pytest.mark.asyncio
async def test_uncollected_child_prevents_question_without_dropping_task(tmp_path):
    from types import SimpleNamespace

    from langgraph.runtime import Runtime
    async with open_checkpointer(tmp_path / "c.sqlite") as saver:
        agent, _, _ = agent_at(tmp_path, saver)
        runtime = Runtime(context=SimpleNamespace(subagents=SimpleNamespace(uncollected_ids=["child-1"]), session_key="book", user_input_enabled=True))
        result = await agent._ask_user_mw.aafter_model({"messages": [ask()]}, runtime)
        assert "wait_subagent" in result["messages"][0].content
        assert not (await agent.user_input.inspect("book")).pending


@pytest.mark.asyncio
async def test_mixed_calls_all_rejected_before_sandbox(tmp_path):
    calls = ask().tool_calls + [{"name": "write_file", "id": "write-1", "args": {"path": "/workspace/x", "content": "x"}}]
    async with open_checkpointer(tmp_path / "c.sqlite") as saver:
        agent, provider, sandbox = agent_at(tmp_path, saver, [ask(calls), AIMessage(content="重新确认")])
        assert await agent.process_direct("开始", "book") == "重新确认"
        assert sandbox.prepares == 0
        receipts = [m for m in (await agent.inspect_state("book")).values["messages"] if isinstance(m, ToolMessage)]
        assert {m.tool_call_id for m in receipts} == {"ask-1", "write-1"}
        assert all("Error" in m.content for m in receipts)


@pytest.mark.asyncio
async def test_cancel_closes_question_and_rejects_old_answer(tmp_path):
    async with open_checkpointer(tmp_path / "c.sqlite") as saver:
        agent, provider, _ = agent_at(tmp_path, saver)
        with pytest.raises(UserInputRequired):
            await agent.process_direct("开始", "book")
        rid = (await agent.user_input.inspect("book")).question["request_id"]
        await agent.user_input.cancel("book", rid)
        assert not (await agent.user_input.inspect("book")).pending
        with pytest.raises(Exception, match="question_closed"):
            await agent.user_input.save("book", rid, ANSWERS)
        assert len(provider.calls) == 1


@pytest.mark.asyncio
async def test_reused_model_call_id_does_not_alias_question_history(tmp_path):
    async with open_checkpointer(tmp_path / "c.sqlite") as saver:
        agent, _, _ = agent_at(tmp_path, saver, [ask(), ask(), AIMessage(content="完成")])
        with pytest.raises(UserInputRequired):
            await agent.process_direct("开始", "book")
        first = (await agent.user_input.inspect("book")).question["request_id"]
        await agent.user_input.save("book", first, ANSWERS)
        with pytest.raises(UserInputRequired):
            await agent.resume_direct("book")
        info = await agent.user_input.inspect("book")
        second = info.question["request_id"]
        cards = list(agent.user_input.history(info).values())
        assert [c["request_id"] for c in cards] == [first, second]
        assert [c["status"] for c in cards] == ["answered", "waiting"]
        second_answers = {"depth": {"answers": ["第二个答案"]}}
        await agent.user_input.save("book", second, second_answers)
        cards = list(agent.user_input.history(await agent.user_input.inspect("book")).values())
        assert [c["answers"] for c in cards] == [ANSWERS, second_answers]


@pytest.mark.asyncio
async def test_old_answer_retry_does_not_advance_new_question_checkpoint(tmp_path):
    async with open_checkpointer(tmp_path / "c.sqlite") as saver:
        second_call = [{**ask().tool_calls[0], "id": "ask-2"}]
        agent, _, _ = agent_at(tmp_path, saver, [ask(), ask(second_call), AIMessage(content="完成")])
        with pytest.raises(UserInputRequired):
            await agent.process_direct("开始", "book")
        first = (await agent.user_input.inspect("book")).question["request_id"]
        await agent.user_input.save("book", first, ANSWERS)
        with pytest.raises(UserInputRequired):
            await agent.resume_direct("book")
        second = (await agent.user_input.inspect("book")).question["request_id"]
        original = saver.aput
        async def crash(config, checkpoint, metadata, versions):
            if any(isinstance(m, ToolMessage) and m.tool_call_id == "ask-2" for m in checkpoint["channel_values"].get("messages", [])):
                raise OSError("crash before successor checkpoint")
            return await original(config, checkpoint, metadata, versions)
        saver.aput = crash
        with pytest.raises(OSError):
            await agent.user_input.save("book", second, ANSWERS)
        saver.aput = original
        before = await saver.aget_tuple(agent._run_config("book"))
        assert (await agent.user_input.save("book", first, ANSWERS))["replayed"]
        after = await saver.aget_tuple(agent._run_config("book"))
        assert before.checkpoint["id"] == after.checkpoint["id"]
        assert (await agent.user_input.inspect("book")).saved_reply["request_id"] == second
