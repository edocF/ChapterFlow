"""Offline graph regression checks, isolated from lesson 5 learner context exercises."""

import asyncio
import tempfile
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from chapterflow.agent.loop import AgentLoop, NO_RESPONSE
from chapterflow.providers.base import LLMProvider
from sandbox_support import OfflineSandboxManager


class ScriptedProvider(LLMProvider):
    """Return predefined model messages while recording each input."""

    def __init__(self, responses):
        super().__init__()
        self.responses = responses
        self.seen = []

    def get_default_model(self):
        return "offline"

    async def chat(
        self, messages, tools=None, model=None, max_tokens=4096, temperature=0.7, config=None
    ):
        self.seen.append((list(messages), config))
        return self.responses[len(self.seen) - 1]


class Recorder(BaseCallbackHandler):
    def __init__(self):
        self.tools = []

    def on_tool_start(self, serialized, input_str, **kwargs):
        self.tools.append((serialized["name"], kwargs.get("metadata", {})))


def call(name, args, ident):
    return {"name": name, "args": args, "id": ident}


def make_agent(provider, workspace, **kwargs):
    agent = AgentLoop(provider, workspace, sandbox=OfflineSandboxManager(workspace), **kwargs)
    # 仅为图回归提供假上下文，不是第 5 课的环境消息插入练习答案。
    agent.context.build_model_messages = lambda history, **kwargs: [
        SystemMessage(content="test prefix"), HumanMessage(content="test environment"), *history,
    ]
    return agent


async def check_budget_stop(agent, text):
    try:
        result = await agent.process_direct(text)
    except NotImplementedError as exc:
        assert "_finish_limit_node" in str(exc), "Unexpected incomplete exercise"
    else:
        assert result == NO_RESPONSE


async def check(ws):
    (ws / "note.txt").write_text("lesson4-check", encoding="utf-8")
    provider = ScriptedProvider([AIMessage(content="hello")])
    agent = make_agent(provider, ws)
    assert await agent.process_direct("hi") == "hello"
    assert len(provider.seen) == 1
    assert [type(m) for m in provider.seen[0][0]] == [SystemMessage, HumanMessage, HumanMessage]
    print("PASS 1: direct answer and initial context")

    request = AIMessage(content="", tool_calls=[
        call("list_dir", {"path": "/workspace"}, "call_list"),
        call("read_file", {"path": "/workspace/note.txt"}, "call_read"),
    ])
    provider = ScriptedProvider([request, AIMessage(content="done")])
    agent = make_agent(provider, ws)
    recorder = Recorder()
    config = {
        "callbacks": [recorder], "metadata": {"check": "lesson4"}, "recursion_limit": 41,
        "configurable": {"thread_id": "lesson4:offline"},
    }
    final = await agent.graph.ainvoke(
        {"messages": [HumanMessage(content="read")], "iterations": 0}, config=config
    )
    results = [m for m in final["messages"] if isinstance(m, ToolMessage)]
    assert [m.tool_call_id for m in results] == ["call_list", "call_read"]
    assert [m.name for m in results] == ["list_dir", "read_file"]
    assert "lesson4-check" in results[1].content
    assert len(provider.seen[1][0]) == 6 and provider.seen[1][0][-3] == request
    assert final["iterations"] == 2
    print("PASS 2: multiple calls, result IDs, accumulated messages and iterations")

    assert [name for name, _ in recorder.tools] == ["list_dir", "read_file"]
    assert all(meta["check"] == "lesson4" for _, meta in recorder.tools)
    assert all(cfg["metadata"]["check"] == "lesson4" for _, cfg in provider.seen)
    print("PASS 3: callback and metadata propagation")

    provider = ScriptedProvider([
        AIMessage(content="", tool_calls=[
            call("missing_tool", {}, "missing"), call("read_file", {}, "invalid"),
        ]),
        AIMessage(content="recovered"),
    ])
    agent = make_agent(provider, ws)
    assert await agent.process_direct("errors") == "recovered"
    results = [m for m in provider.seen[1][0] if isinstance(m, ToolMessage)]
    assert len(results) == 2 and all(m.content.startswith("Error") for m in results)
    print("PASS 4: missing tool and invalid arguments return results without crashing")

    provider = ScriptedProvider([
        AIMessage(content="", tool_calls=[call("list_dir", {"path": "/workspace"}, f"limit_{i}")])
        for i in range(20)
    ])
    agent = make_agent(provider, ws, max_iterations=20)
    await check_budget_stop(agent, "keep calling")
    assert len(provider.seen) == 20
    assert sum(isinstance(m, ToolMessage) for m in provider.seen[-1][0]) == 19
    print("PASS 5: 20 model calls route to finish_limit without GraphRecursionError")

    provider = ScriptedProvider([
        AIMessage(content="", tool_calls=[call("list_dir", {"path": "/workspace"}, "one")]),
    ])
    agent = make_agent(provider, ws, max_iterations=1)
    await check_budget_stop(agent, "one")
    assert len(provider.seen) == 1
    print("PASS 6: limit=1 routes to finish_limit before executing pending tools")

    provider = ScriptedProvider([AIMessage(content="first"), AIMessage(content="second")])
    agent = make_agent(provider, ws)
    await agent.process_direct("alpha", "same:session")
    await agent.process_direct("beta", "same:session")
    assert len(provider.seen[1][0]) == 3 and provider.seen[1][0][-1].content == "beta"
    assert all(m.content != "alpha" for m in provider.seen[1][0])
    print("PASS 7: no-checkpointer graph remains isolated between calls")


if __name__ == "__main__":
    project = Path(__file__).resolve().parents[1]
    # Keep all temporary files and recursive cleanup inside this project.
    with tempfile.TemporaryDirectory(prefix=".lesson4-check-", dir=project) as directory:
        workspace = Path(directory).resolve()
        if not workspace.is_relative_to(project) or workspace == project:
            raise RuntimeError("Check workspace must be a child of the project")
        asyncio.run(check(workspace))
    print("7/7 graph checks passed; lesson 5 learner context/finalizer are tested separately")
