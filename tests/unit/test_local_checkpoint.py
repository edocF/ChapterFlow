import asyncio

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, MessagesState, StateGraph

from chapterflow.config.schema import Config, Settings
from chapterflow.session.checkpoint import open_checkpointer
from chapterflow.session.lock import SessionGuard


def test_local_storage_defaults_do_not_require_database(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert Settings(_env_file=None).database_url is None
    config = Config(storage={"root": str(tmp_path)}, _env_file=None)
    assert config.storage_root == tmp_path
    assert config.checkpoint_path == tmp_path / "runtime" / "checkpoints.sqlite"


@pytest.mark.asyncio
async def test_checkpoint_survives_reopen(tmp_path):
    path = tmp_path / "runtime" / "checkpoints.sqlite"
    config = {"configurable": {"thread_id": "livingbook:test"}}

    def build(saver):
        graph = StateGraph(MessagesState)
        graph.add_node("answer", lambda state: {"messages": [AIMessage(content="saved")]})
        graph.add_edge(START, "answer")
        graph.add_edge("answer", END)
        return graph.compile(checkpointer=saver, interrupt_before=["answer"])

    async with open_checkpointer(path) as saver:
        await build(saver).ainvoke({"messages": [HumanMessage(content="hello")]}, config)
    async with open_checkpointer(path) as saver:
        graph = build(saver)
        snapshot = await graph.aget_state(config)
        assert snapshot.next == ("answer",)
        assert snapshot.values["messages"][0].content == "hello"
        result = await graph.ainvoke(None, config)
        assert result["messages"][-1].content == "saved"


@pytest.mark.asyncio
async def test_session_lock_shared_across_guards():
    from chapterflow.errors import UserFacingError

    async with SessionGuard().hold("same"):
        with pytest.raises(UserFacingError, match="already running"):
            async with SessionGuard().hold("same"):
                pytest.fail("same session entered twice")
        async with SessionGuard().hold("other"):
            await asyncio.sleep(0)
    async with SessionGuard().hold("same"):
        pass


@pytest.mark.asyncio
async def test_session_lock_excludes_another_loop_in_same_process():
    from chapterflow.errors import UserFacingError

    async def second_loop():
        async with SessionGuard().hold("cross-thread"):
            return "incorrectly entered"

    async with SessionGuard().hold("cross-thread"):
        with pytest.raises(UserFacingError):
            await asyncio.to_thread(lambda: asyncio.run(second_loop()))
