import pytest

from chapterflow.agent.graph import execute_tool_calls


@pytest.mark.asyncio
async def test_progress_shows_paths_and_failures_without_raw_arguments():
    class Tools:
        async def execute(self, name, args, config=None):
            return "Error writing file: schema mismatch" if name == "write_file" else "success"

    events = []
    def record(kind, **data):
        events.append({"kind": kind, **data})

    await execute_tool_calls([
        {"id": "w1", "name": "write_file", "args": {"path": "/workspace/work/book.json", "content": "secret-source"}},
        {"id": "e1", "name": "exec", "args": {"command": "echo secret-token"}},
    ], Tools(), {}, on_progress=record)
    assert [event["kind"] for event in events] == ["tool_started", "tool_finished", "tool_started", "tool_finished"]
    assert events[0]["detail"] == "/workspace/work/book.json"
    assert events[1]["success"] is False
    assert events[-1]["success"] is True
    assert "secret" not in str(events)


@pytest.mark.asyncio
async def test_research_progress_gets_parent_id_without_changing_session_config():
    received = []

    class Tools:
        async def execute(self, name, args, config=None):
            received.append(config)
            return "ok"

    config = {"configurable": {"thread_id": "session"}}
    await execute_tool_calls([
        {"id": "search", "name": "deep_search", "args": {"topic": "topic"}},
        {"id": "read", "name": "read_file", "args": {"path": "/workspace/a.md"}},
    ], Tools(), config)
    assert received[0]["configurable"] == {"thread_id": "session", "tool_call_id": "search"}
    assert received[1] is config
    assert config == {"configurable": {"thread_id": "session"}}
