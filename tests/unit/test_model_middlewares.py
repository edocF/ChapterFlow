import json

import pytest
from langchain.agents import create_agent
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    TodoListMiddleware,
    ToolErrorMiddleware,
)
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver

from chapterflow.agent.context import ContextBuilder
from chapterflow.agent.middleware.model_context import (
    ContextPromptMiddleware,
    InspectImageMiddleware,
    InvalidToolCallMiddleware,
    ToolFoldingMiddleware,
    WebResultMiddleware,
)
from chapterflow.agent.state import ChapterFlowAgentState, RunContext
from chapterflow.config.schema import SandboxConfig, ToolFoldingConfig
from chapterflow.livingbook.workspace import create_book
from chapterflow.sandbox.manager import SandboxManager
from tests.fakes.chat_model import FakeChatModel


@pytest.mark.asyncio
async def test_context_prompt_middleware_freezes_prefix(tmp_path):
    ctx = ContextBuilder(tmp_path)

    @tool
    def ping(x: str) -> str:
        """Ping."""
        return x

    todos = [{"content": "step1", "status": "in_progress"}]
    fake = FakeChatModel(
        replies=[
            AIMessage(content="", tool_calls=[{"name": "ping", "args": {"x": "1"}, "id": "p1", "type": "tool_call"}]),
            AIMessage(content="done"),
        ]
    )
    graph = create_agent(
        model=fake,
        tools=[ping],
        middleware=[
            ModelCallLimitMiddleware(run_limit=4, exit_behavior="end"),
            TodoListMiddleware(system_prompt=""),
            ContextPromptMiddleware(ctx),
            ToolErrorMiddleware(on_error=lambda e, _req: f"Error: {e}"),
        ],
        state_schema=ChapterFlowAgentState,
        context_schema=RunContext,
    )
    env = ctx.build_environment_context(required_output="book")
    result = await graph.ainvoke(
        {
            "messages": [
                HumanMessage(content="start", additional_kwargs={"turn_environment": env}),
                AIMessage(
                    content="planned",
                    tool_calls=[{"name": "write_todos", "args": {"todos": todos}, "id": "w1", "type": "tool_call"}],
                ),
                ToolMessage(content=f"Updated todo list to {todos}", name="write_todos", tool_call_id="w1"),
                AIMessage(content="working"),
            ],
            "required_output": "book",
        },
        context=RunContext(session_key="s1"),
    )
    assert result["messages"][-1].content == "done"
    first_sys = fake.calls[0]["messages"][0]
    second_sys = fake.calls[1]["messages"][0]
    assert first_sys.content == second_sys.content == ctx.build_system_prompt()
    assert isinstance(first_sys.content, str)


@pytest.mark.asyncio
async def test_tool_folding_middleware_persists_folded_ids_without_mutating_transcript():
    big_text = "A" * 5000

    @tool
    def read_file(path: str) -> str:
        """Read file content."""
        return f"{path}:{big_text}"

    fake = FakeChatModel(
        replies=[
            AIMessage(content="", tool_calls=[{"name": "read_file", "args": {"path": "a.txt"}, "id": "r1", "type": "tool_call"}]),
            AIMessage(content="", tool_calls=[{"name": "read_file", "args": {"path": "b.txt"}, "id": "r2", "type": "tool_call"}]),
            AIMessage(content="final"),
        ]
    )
    policy = ToolFoldingConfig(enabled=True, trigger_tokens=500, target_tokens=100, keep_batches=1, min_savings=100)
    graph = create_agent(
        model=fake,
        tools=[read_file],
        middleware=[
            ModelCallLimitMiddleware(run_limit=5, exit_behavior="end"),
            ToolFoldingMiddleware(policy),
            ToolErrorMiddleware(on_error=lambda e, _req: f"Error: {e}"),
        ],
        state_schema=ChapterFlowAgentState,
        context_schema=RunContext,
        checkpointer=MemorySaver(),
    )
    cfg = {"configurable": {"thread_id": "fold-1"}}
    res = await graph.ainvoke(
        {"messages": [HumanMessage(content="go")]},
        config=cfg,
        context=RunContext(session_key="fold-1"),
    )
    assert res["folded_results"]
    raw_tool_msgs = [m for m in res["messages"] if isinstance(m, ToolMessage)]
    assert len(raw_tool_msgs[0].content) > 5000
    third_call_tools = [m for m in fake.calls[2]["messages"] if isinstance(m, ToolMessage)]
    assert "[Folded result:" in third_call_tools[0].content


@pytest.mark.asyncio
async def test_web_result_middleware_saves_oversized_result_and_projects_preview(tmp_path):
    book_id = "1" * 32
    create_book(tmp_path, book_id=book_id, title="Ocean", goal="Learn ocean")
    sandbox = SandboxManager(SandboxConfig(), tmp_path, storage_root=tmp_path)

    @tool
    def web_search(query: str) -> str:
        """Fake search."""
        rows = [{"title": f"Item {i}", "source_url": f"https://example.com/{i}", "snippet": "S" * 400} for i in range(25)]
        return json.dumps({"kind": "web", "query": query, "provider": "deepseek", "results": rows})

    fake = FakeChatModel(
        replies=[
            AIMessage(content="", tool_calls=[{"name": "web_search", "args": {"query": "ocean"}, "id": "ws1", "type": "tool_call"}]),
            AIMessage(content="summarized"),
        ]
    )
    graph = create_agent(
        model=fake,
        tools=[web_search],
        middleware=[
            ModelCallLimitMiddleware(run_limit=4, exit_behavior="end"),
            WebResultMiddleware(sandbox),
            ToolErrorMiddleware(on_error=lambda e, _req: f"Error: {e}"),
        ],
        state_schema=ChapterFlowAgentState,
        context_schema=RunContext,
    )
    session = f"livingbook:{book_id}"
    res = await graph.ainvoke(
        {"messages": [HumanMessage(content="search ocean")]},
        config={"configurable": {"thread_id": session}},
        context=RunContext(session_key=session),
    )
    stored_tool = next(m for m in res["messages"] if isinstance(m, ToolMessage))
    assert isinstance(stored_tool.artifact, dict) and "web_preview" in stored_tool.artifact
    model_seen_tool = next(m for m in fake.calls[1]["messages"] if isinstance(m, ToolMessage))
    assert len(model_seen_tool.content) <= 6000


@pytest.mark.asyncio
async def test_inspect_image_middleware_disables_deepseek_thinking_and_falls_back():
    class _StubInspectTool:
        name = "inspect_image"

        async def model_messages(self, messages):
            if not messages or not isinstance(messages[-1], ToolMessage) or messages[-1].name != self.name:
                return messages, False, []
            receipt = messages[-1]
            updated = receipt.model_copy(
                update={"content": json.dumps({"images": [{"number": 1, "status": "viewable"}]})}
            )
            multimodal = receipt.model_copy(
                update={
                    "content": [
                        {"type": "text", "text": "x"},
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA==", "detail": "high"}},
                    ]
                }
            )
            prepared = [multimodal if m is receipt else m for m in messages]
            return prepared, True, [updated]

        @staticmethod
        def mark_delivery_failed(receipts):
            for r in receipts:
                r.content = json.dumps(
                    {"images": [{"number": 1, "status": "unavailable", "reason": "Image preview could not be sent to the model."}]}
                )

    @tool
    def inspect_image(image_urls: list[str]) -> str:
        """Inspect."""
        return json.dumps({"images": [{"number": 1, "status": "pending"}]})

    fake = FakeChatModel(
        openai_api_base="https://api.deepseek.com",
        replies=[
            AIMessage(content="", tool_calls=[{"name": "inspect_image", "args": {"image_urls": ["https://a.test/1.png"]}, "id": "i1", "type": "tool_call"}]),
            ValueError("vision rejected"),
            AIMessage(content="text fallback reply"),
        ],
    )
    graph = create_agent(
        model=fake,
        tools=[inspect_image],
        middleware=[
            ModelCallLimitMiddleware(run_limit=5, exit_behavior="end"),
            InspectImageMiddleware(_StubInspectTool()),  # type: ignore[arg-type]
            ToolErrorMiddleware(on_error=lambda e, _req: f"Error: {e}"),
        ],
        state_schema=ChapterFlowAgentState,
        context_schema=RunContext,
    )
    res = await graph.ainvoke({"messages": [HumanMessage(content="check img")]})
    assert res["messages"][-1].content == "text fallback reply"
    assert fake.calls[1]["bound_kwargs"].get("extra_body") == {"thinking": {"type": "disabled"}}
    tool_msg = next(m for m in res["messages"] if isinstance(m, ToolMessage))
    assert "unavailable" in tool_msg.content


@pytest.mark.asyncio
async def test_invalid_tool_call_middleware_recovers_empty_tool_calls():
    @tool
    def echo(x: str) -> str:
        """Echo."""
        return x

    fake = FakeChatModel(
        replies=[
            AIMessage(content="", invalid_tool_calls=[{"name": "echo", "args": "{bad", "id": "bad1", "error": "json", "type": "invalid_tool_call"}]),
            AIMessage(content="fixed!"),
        ]
    )
    graph = create_agent(
        model=fake,
        tools=[echo],
        middleware=[
            InvalidToolCallMiddleware(),
            ModelCallLimitMiddleware(run_limit=4, exit_behavior="end"),
            ToolErrorMiddleware(on_error=lambda e, _req: f"Error: {e}"),
        ],
        state_schema=ChapterFlowAgentState,
        context_schema=RunContext,
    )
    res = await graph.ainvoke({"messages": [HumanMessage(content="run")]})
    assert res["messages"][-1].content == "fixed!"
    assert any(isinstance(m, ToolMessage) and m.tool_call_id == "bad1" for m in res["messages"])
