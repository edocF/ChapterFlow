"""不访问模型、PostgreSQL 或 Docker 的 SQLite 重启恢复检查。"""

import tempfile
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, MessagesState, StateGraph

from chapterflow.session.checkpoint import open_checkpointer, run_async


async def check():
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "checkpoints.sqlite"
        config = {"configurable": {"thread_id": "local-check"}}
        builder = StateGraph(MessagesState)
        builder.add_node("reply", lambda state: {"messages": [AIMessage(content="restored")]})
        builder.add_edge(START, "reply")
        builder.add_edge("reply", END)
        async with open_checkpointer(path) as saver:
            graph = builder.compile(checkpointer=saver, interrupt_before=["reply"])
            await graph.ainvoke({"messages": [HumanMessage(content="hello")]}, config)
        async with open_checkpointer(path) as saver:
            graph = builder.compile(checkpointer=saver)
            assert (await graph.aget_state(config)).next == ("reply",)
            result = await graph.ainvoke(None, config)
            assert result["messages"][-1].content == "restored"
    print("PASS: SQLite pending execution survives close/reopen and resumes")


if __name__ == "__main__":
    run_async(check())
