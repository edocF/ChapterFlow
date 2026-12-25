import json
from typing import get_args

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel

from chapterflow.authoring.stage_agent import (
    StageAgentSpec,
    build_stage_agent,
    run_stage_agent,
)
from chapterflow.config.schema import SandboxConfig, ToolFoldingConfig
from chapterflow.livingbook.workspace import create_book
from chapterflow.runtime.events import EventKind
from chapterflow.sandbox.manager import SandboxManager
from tests.fakes.chat_model import FakeChatModel


class _Out(BaseModel):
    title: str


def test_event_kind_includes_authoring_workflow_events() -> None:
    kinds = set(get_args(EventKind))
    assert {
        "stage_started",
        "stage_finished",
        "review_round",
        "publication_halted",
        "publication_degraded",
    }.issubset(kinds)


@pytest.mark.asyncio
async def test_build_and_run_stage_agent_tags_progress_and_freezes_env() -> None:
    @tool
    def lookup(topic: str) -> str:
        """Look up a topic."""
        return f"notes:{topic}"

    events: list[tuple[str, dict]] = []
    model = FakeChatModel(
        replies=[
            AIMessage(
                content="Checking topic first.",
                tool_calls=[
                    {
                        "name": "lookup",
                        "args": {"topic": "event-loop"},
                        "id": "call_1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content='{"title": "Loop"}'),
            AIMessage(
                content="Checking topic first.",
                tool_calls=[
                    {
                        "name": "lookup",
                        "args": {"topic": "event-loop"},
                        "id": "call_2",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content='{"title": "Loop"}'),
        ]
    )
    spec = StageAgentSpec(
        stage="architect",
        actor="PedagogicalArchitect",
        system_prompt="Design a chapter script.",
        tools=[lookup],
        max_iterations=4,
    )
    agent = build_stage_agent(spec, chat_model=model)
    frozen_env = "<env turn_started_at='2026-12-18T10:00:00Z'/>"

    result = await run_stage_agent(
        agent,
        "Build script",
        stage="architect",
        actor="PedagogicalArchitect",
        thread_id="book1:01:architect",
        frozen_env=frozen_env,
        on_progress=lambda kind, **kw: events.append((kind, kw)),
    )

    assert result["output_text"] == '{"title": "Loop"}'
    assert result["structured_response"] is None
    assert result["sandbox"] is None
    assert any(
        k == "stage_started"
        and kw.get("stage") == "architect"
        and kw.get("actor") == "PedagogicalArchitect"
        for k, kw in events
    )
    assert any(
        k == "stage_finished"
        and kw.get("success") is True
        and kw.get("stage") == "architect"
        and kw.get("actor") == "PedagogicalArchitect"
        for k, kw in events
    )
    for expected_kind in ("model_started", "message", "tool_started", "tool_finished"):
        matching = [kw for k, kw in events if k == expected_kind]
        assert matching, f"expected {expected_kind} event"
        assert all(
            kw.get("stage") == "architect" and kw.get("actor") == "PedagogicalArchitect"
            for kw in matching
        )

    # Re-running with the same frozen_env produces identical system + human prefix.
    await run_stage_agent(
        agent,
        "Build script",
        stage="architect",
        actor="PedagogicalArchitect",
        thread_id="book1:01:architect:2",
        frozen_env=frozen_env,
    )
    first_prefix = [(m.type, m.content) for m in model.calls[0]["messages"][:2]]
    second_prefix = [(m.type, m.content) for m in model.calls[2]["messages"][:2]]
    assert first_prefix == second_prefix
    assert "2026-12-18T10:00:00Z" in str(model.calls[0]["messages"][1].content)


@pytest.mark.asyncio
async def test_run_stage_agent_emits_stage_finished_false_on_error() -> None:
    events: list[tuple[str, dict]] = []
    model = FakeChatModel(replies=[RuntimeError("model boom")])
    spec = StageAgentSpec(
        stage="research",
        actor="WebResearcher",
        system_prompt="Research the topic.",
        tools=[],
        max_iterations=3,
    )
    agent = build_stage_agent(spec, chat_model=model)

    with pytest.raises(RuntimeError, match="model boom"):
        await run_stage_agent(
            agent,
            "Find sources",
            stage="research",
            actor="WebResearcher",
            thread_id="book1:01:research",
            frozen_env="<env/>",
            on_progress=lambda kind, **kw: events.append((kind, kw)),
        )

    assert events[0][0] == "stage_started"
    assert events[-1][0] == "stage_finished"
    assert events[-1][1]["success"] is False
    assert events[-1][1]["stage"] == "research"
    assert events[-1][1]["actor"] == "WebResearcher"


@pytest.mark.asyncio
async def test_build_stage_agent_validation_and_unconfigured_model() -> None:
    with pytest.raises(ValueError, match="sandbox"):
        build_stage_agent(
            StageAgentSpec(
                stage="interactive",
                actor="InteractiveDesigner",
                system_prompt="Build simulator.",
                tools=[],
                use_sandbox=True,
            ),
            chat_model=FakeChatModel(),
            sandbox=None,
        )

    with pytest.raises(ValueError, match="sandbox"):
        build_stage_agent(
            StageAgentSpec(
                stage="research",
                actor="WebResearcher",
                system_prompt="Search web.",
                tools=[],
                use_web_results=True,
            ),
            chat_model=FakeChatModel(),
            sandbox=None,
        )

    with pytest.raises(ValueError, match="max_iterations"):
        build_stage_agent(
            StageAgentSpec(
                stage="author",
                actor="Author",
                system_prompt="Write.",
                tools=[],
                max_iterations=0,
            ),
            chat_model=FakeChatModel(),
        )

    unconfigured = build_stage_agent(
        StageAgentSpec(
            stage="author",
            actor="Author",
            system_prompt="Write.",
            tools=[],
        ),
        chat_model=None,
    )
    events: list[tuple[str, dict]] = []
    with pytest.raises(RuntimeError, match="No chat model"):
        await run_stage_agent(
            unconfigured,
            "Write section",
            stage="author",
            actor="Author",
            thread_id="book1:01:author",
            frozen_env="<env/>",
            on_progress=lambda kind, **kw: events.append((kind, kw)),
        )
    assert events[-1][0] == "stage_finished"
    assert events[-1][1]["success"] is False


@pytest.mark.asyncio
async def test_stage_agent_handles_invalid_tool_call_tool_error_and_call_limit() -> None:
    @tool
    def fragile(x: str) -> str:
        """Fragile tool."""
        raise RuntimeError(f"bad input: {x}")

    model = FakeChatModel(
        replies=[
            AIMessage(
                content="",
                invalid_tool_calls=[
                    {
                        "name": "fragile",
                        "args": "{broken",
                        "id": "inv_1",
                        "error": "invalid json",
                        "type": "invalid_tool_call",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "fragile",
                        "args": {"x": "boom"},
                        "id": "call_err",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "fragile",
                        "args": {"x": "loop"},
                        "id": "call_3",
                        "type": "tool_call",
                    }
                ],
            ),
        ]
    )
    spec = StageAgentSpec(
        stage="author",
        actor="LeadAuthor",
        system_prompt="Draft section.",
        tools=[fragile],
        max_iterations=3,
    )
    agent = build_stage_agent(spec, chat_model=model)
    result = await run_stage_agent(
        agent,
        "Draft",
        stage="author",
        actor="LeadAuthor",
        thread_id="book1:01:author",
        frozen_env="<env/>",
        max_iterations=3,
    )
    tool_msgs = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert any(m.tool_call_id == "inv_1" for m in tool_msgs)
    assert any("Error executing fragile: bad input: boom" in str(m.content) for m in tool_msgs)
    assert len(model.calls) == 3


@pytest.mark.asyncio
async def test_stage_agent_supports_response_format_and_optional_middlewares(tmp_path) -> None:
    book_id = "2" * 32
    create_book(tmp_path, book_id=book_id, title="Async", goal="Learn async")
    sandbox = SandboxManager(SandboxConfig(), tmp_path, storage_root=tmp_path)

    # 1. response_format structured output
    structured_model = FakeChatModel(
        replies=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "_Out",
                        "args": {"title": "Structured Loop"},
                        "id": "struct_1",
                        "type": "tool_call",
                    }
                ],
            )
        ]
    )
    structured_agent = build_stage_agent(
        StageAgentSpec(
            stage="architect",
            actor="PedagogicalArchitect",
            system_prompt="Return structured output.",
            tools=[],
            response_format=_Out,
        ),
        chat_model=structured_model,
    )
    structured_res = await run_stage_agent(
        structured_agent,
        "Produce title",
        stage="architect",
        actor="PedagogicalArchitect",
        thread_id="book1:01:architect:struct",
        frozen_env="<env/>",
    )
    assert structured_res["structured_response"] == _Out(title="Structured Loop")

    # 2. use_sandbox=True prepares and threads sandbox binding
    class _StubSandbox:
        def __init__(self) -> None:
            self.prepares = 0

        def is_prepared(self, binding) -> bool:
            return isinstance(binding, dict) and binding.get("id") == "sb-stage"

        async def prepare(self, key: str, binding) -> dict[str, str]:
            self.prepares += 1
            return {"id": "sb-stage", "key": key}

    class _ReadFileTool(BaseTool):
        name: str = "read_file"
        description: str = "Read."

        def _run(self, **kwargs):
            raise NotImplementedError

        async def _arun(self, path: str, *, config: RunnableConfig) -> str:
            return json.dumps({"path": path, "sandbox": config["configurable"].get("sandbox")})

    stub_sb = _StubSandbox()
    sb_model = FakeChatModel(
        replies=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "read_file",
                        "args": {"path": "/workspace/a.txt"},
                        "id": "sb_1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="read complete"),
        ]
    )
    sb_agent = build_stage_agent(
        StageAgentSpec(
            stage="interactive",
            actor="InteractiveDesigner",
            system_prompt="Use sandbox.",
            tools=[_ReadFileTool()],
            use_sandbox=True,
        ),
        chat_model=sb_model,
        sandbox=stub_sb,  # type: ignore[arg-type]
    )
    sb_res = await run_stage_agent(
        sb_agent,
        "Check file",
        stage="interactive",
        actor="InteractiveDesigner",
        thread_id="book1:01:interactive",
        frozen_env="<env/>",
    )
    assert sb_res["sandbox"] == {"id": "sb-stage", "key": "book1:01:interactive"}
    assert stub_sb.prepares == 1

    # 3. use_web_results + use_tool_folding + use_inspect_image
    @tool
    def web_search(query: str) -> str:
        """Fake search."""
        rows = [
            {
                "title": f"Item {i}",
                "source_url": f"https://example.com/{i}",
                "snippet": "S" * 400,
            }
            for i in range(25)
        ]
        return json.dumps(
            {"kind": "web", "query": query, "provider": "deepseek", "results": rows}
        )

    @tool
    def big_read(path: str) -> str:
        """Read big content."""
        return f"{path}:" + ("B" * 4000)

    folding_model = FakeChatModel(
        replies=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "web_search",
                        "args": {"query": "asyncio"},
                        "id": "ws_1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "big_read",
                        "args": {"path": "a.txt"},
                        "id": "br_1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "big_read",
                        "args": {"path": "b.txt"},
                        "id": "br_2",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="done"),
        ]
    )
    folding_policy = ToolFoldingConfig(
        enabled=True,
        trigger_tokens=500,
        target_tokens=100,
        keep_batches=1,
        min_savings=100,
    )
    opt_agent = build_stage_agent(
        StageAgentSpec(
            stage="research",
            actor="WebResearcher",
            system_prompt="Research.",
            tools=[web_search, big_read],
            use_web_results=True,
            use_tool_folding=True,
            use_inspect_image=True,
        ),
        chat_model=folding_model,
        sandbox=sandbox,
        tool_folding=folding_policy,
        inspect_tool=None,
        checkpointer=InMemorySaver(),
    )
    opt_res = await run_stage_agent(
        opt_agent,
        "Search and read",
        stage="research",
        actor="WebResearcher",
        thread_id=f"livingbook:{book_id}",
        frozen_env="<env/>",
    )
    assert opt_res["output_text"] == "done"
    ws_msg = next(
        m
        for m in opt_res["messages"]
        if isinstance(m, ToolMessage) and m.name == "web_search"
    )
    assert isinstance(ws_msg.artifact, dict) and "web_preview" in ws_msg.artifact
    model_seen_ws = next(
        m
        for m in folding_model.calls[1]["messages"]
        if isinstance(m, ToolMessage) and m.name == "web_search"
    )
    assert len(model_seen_ws.content) <= 6000
    last_call_tools = [
        m for m in folding_model.calls[-1]["messages"] if isinstance(m, ToolMessage)
    ]
    assert any("[Folded result:" in str(m.content) for m in last_call_tools)
