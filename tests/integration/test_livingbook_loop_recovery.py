"""Real process exit around the second chapter's SQLite commit."""

import asyncio
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from chapterflow.api.app import create_app
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer
from tests.integration.test_ask_user import ANSWERS, ask
from tests.integration.test_book_completion import Provider
from tests.integration.test_book_http import client_for, config
from tests.integration.test_livingbook_adaptive_loop import (
    BOOK,
    URL,
    MountedFiles,
    append_body,
    chapter_sources,
    create_first,
    write_sources,
)


async def exit_during_append(root, point):
    cfg = config(root)
    store = LibraryStore(cfg.library_path)
    original = store.save_book

    async def crash_on_model(_):
        os._exit(91)

    async def exiting_save(*args, **kwargs):
        async def exit_before_commit():
            os._exit(91)

        if point == "before":
            original_connection = store._connection

            @asynccontextmanager
            async def connection_with_crash():
                async with original_connection() as db:
                    db.commit = exit_before_commit
                    yield db

            store._connection = connection_with_crash
        await original(*args, **kwargs)
        os._exit(91)

    if point in {"before", "after"}:
        store.save_book = exiting_save
    chapter = chapter_sources("02", "第二章")
    partial = {path: value for path, value in chapter.items() if path.endswith("/chapter.json")}
    replies = {
        "before_model": [crash_on_model],
        "after_files": [write_sources(partial), crash_on_model],
        "waiting": [ask()],
    }.get(point, [write_sources(chapter), AIMessage(content="第二章完成")])
    first = (await store.get_book_catalog(BOOK))["chapters"][0]
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        provider = Provider(replies)
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=MountedFiles(root), user_input=True)
        runtime = AgentRuntime(agent)
        async with client_for(create_app(config=cfg, runtime=runtime)) as client:
            started = await client.post(URL + "/turns", json=await append_body(client, first))
            assert started.status_code == 202, started.text
            await runtime.active_turn.wait()
            if point == "waiting" and runtime.active_turn.status == "waiting":
                os._exit(91)
            raise AssertionError(runtime.active_turn.error or "Did not reach the selected exit boundary")


@pytest.mark.asyncio
@pytest.mark.parametrize("point", ["before_model", "after_files", "waiting", "before", "after"])
async def test_process_exit_at_second_chapter_commit_boundary(tmp_path, point):
    first = await create_first(tmp_path)
    cfg = config(tmp_path)
    child = await asyncio.to_thread(subprocess.run, [sys.executable, "-m", __name__, str(tmp_path), point],
                                    capture_output=True, timeout=45)
    assert child.returncode == 91, child.stderr.decode(errors="replace")
    store = LibraryStore(cfg.library_path)
    before_resume = await store.get_book_catalog(BOOK)
    assert before_resume["book_revision"] == (2 if point == "after" else 1)
    assert len(before_resume["chapters"]) == before_resume["book_revision"]
    assert (await store.list_learning_events(BOOK))["events"] == []
    if point == "after_files":
        assert (tmp_path / "books" / BOOK / "work/chapters/02/chapter.json").exists()
        assert not (tmp_path / "books" / BOOK / "work/chapters/02/assessment.json").exists()
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        model_needed = point in {"before_model", "after_files", "waiting"}

        async def resumed_author(kwargs):
            messages = kwargs["messages"]
            assert sum("<continuation_context " in str(m.content) for m in messages) == 1
            assert all(m.content != "写第一章" for m in messages)
            if point == "after_files":
                call, = [c for m in messages if isinstance(m, AIMessage) for c in m.tool_calls
                         if c["args"].get("path") == "/workspace/work/chapters/02/chapter.json"]
                assert any(isinstance(m, ToolMessage) and m.tool_call_id == call["id"] for m in messages)
            return write_sources(chapter_sources("02", "第二章"))

        provider = Provider([resumed_author, AIMessage(content="第二章完成")]) if model_needed else Provider()
        agent = make_livingbook_agent(cfg, provider, saver, store, sandbox=MountedFiles(tmp_path), user_input=True)
        runtime = AgentRuntime(agent)
        async with client_for(create_app(config=cfg, runtime=runtime)) as client:
            state = (await client.get(URL + "/execution")).json()
            assert state["pending"] and state["turn"] is None
            if point == "waiting":
                assert not state["can_resume"]
                rid = state["pending_question"]["request_id"]
                assert (await client.post(URL + f"/questions/{rid}/answer", json={"answers": ANSWERS})).status_code == 200
                assert not provider.calls
            else:
                assert state["can_resume"]
            assert (await client.post(URL + "/turns", json={"resume": True})).status_code == 202
            await runtime.active_turn.wait()
            assert runtime.active_turn.status == "completed", runtime.active_turn.error
            assert len(provider.calls) == (2 if model_needed else 0)
            final = await store.get_book_catalog(BOOK)
            assert final["book_revision"] == 2 and len(final["chapters"]) == 2
            assert final["chapters"][0] == first and final["chapters"][1]["version"] == 1
            if point == "after":
                assert final == before_resume


if __name__ == "__main__":
    asyncio.run(exit_during_append(Path(sys.argv[1]), sys.argv[2]))
