"""真实沙箱验收：分文件创作、校验、整书保存与提交后恢复；不调用模型服务。"""

import json
import tempfile
import uuid
from pathlib import Path

from langchain_core.messages import AIMessage

from chapterflow.config.loader import load_config
from chapterflow.errors import UserFacingError
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from chapterflow.livingbook.workspace import create_book
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer, run_async


def documents():
    prefix = "/workspace/work/chapters/01/"
    return {
        "/workspace/work/book.json": {"chapters": ["01"]},
        prefix + "chapter.json": {"schema_version": "chapter-package-v1", "title": "事件循环",
            "learning_goal": "理解调度", "estimated_minutes": 5, "root": "root", "sources": [],
            "handoff": {"summary": "理解基本调度", "next_focus": "控制并发"}},
        prefix + "components/root.json": {"type": "ChapterRoot", "props": {}, "children": ["explanation"]},
        prefix + "components/explanation.json": {"type": "RichText", "props": {"content": "解释事件循环"}, "children": []},
        prefix + "assessment.json": {},
    }


class Author:
    def __init__(self):
        self.calls = 0

    def get_default_model(self):
        return "controlled-provider"

    async def chat(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return AIMessage(content="写入分文件书稿", tool_calls=[
                {"id": uuid.uuid4().hex, "name": "write_file", "args": {"path": path, "content": json.dumps(content, ensure_ascii=False)}}
                for path, content in documents().items()
            ])
        return AIMessage(content="书本已完成")


async def check():
    config = load_config()
    created = create_book(config.storage_root, title="[整书验收] " + uuid.uuid4().hex[:8], goal="验证分文件书稿和完成保存")
    session, book_id = created["session_key"], created["book_id"]
    runtime_root = config.storage_root / "runtime"
    runtime_root.mkdir(parents=True, exist_ok=True)
    last_agent, binding = None, None
    with tempfile.TemporaryDirectory(prefix="book-completion-", dir=runtime_root) as temporary:
        library_path = Path(temporary) / "library.sqlite"
        checkpoint = Path(temporary) / "checkpoints.sqlite"
        store = LibraryStore(library_path)
        await store.setup()
        try:
            async with open_checkpointer(checkpoint) as saver:
                author = Author()
                agent = last_agent = make_livingbook_agent(config, author, saver, store)
                runtime = AgentRuntime(agent)
                try:
                    turn = runtime.start("生成一本可阅读的书", session, required_output="book")
                    await turn.wait()
                    assert turn.status == "completed", turn.error
                    first = await store.get_book_catalog(book_id)
                    assert first is not None and first["book_revision"] == 1
                    chapter_id = first["chapters"][0]["chapter_id"]
                    assert (await store.get_chapter(book_id, chapter_id))["version"] == 1
                    state = await agent.inspect_state(session)
                    binding = state.values["sandbox"]
                    tool_config = {"configurable": {"thread_id": session, "sandbox": binding}}
                    component = "/workspace/work/chapters/01/components/explanation.json"
                    original_component = await agent.sandbox.filesystem(tool_config, "read", path=component)
                    large = json.dumps({"type": "RichText", "props": {"content": "x" * 70_000 + "old_marker"}, "children": []})
                    result = await agent.sandbox.run(tool_config, ["/usr/local/bin/python", "-I", "-c",
                        "import pathlib,sys;pathlib.Path(sys.argv[1]).write_text(sys.argv[2],encoding='utf-8')", component, large])
                    assert result.error is None and result.exit_code == 0
                    await agent.sandbox.filesystem(tool_config, "read", path=component)
                    edited = await agent.tools.execute("edit_file", {"path": component, "old_text": "old_marker", "new_text": "new_marker"}, tool_config)
                    assert edited.startswith("Successfully"), edited[:500]
                    assert "new_marker" in (await agent.sandbox.filesystem(tool_config, "read", path=component))["content"]
                    restored_component = await agent.tools.execute("write_file", {"path": component, "content": original_component["content"]}, tool_config)
                    assert restored_component.startswith("Successfully"), restored_component
                    index = "/workspace/work/book.json"
                    before = await agent.sandbox.filesystem(tool_config, "read", path=index)
                    invalid = await agent.tools.execute("edit_file", {"path": index, "old_text": '"01"', "new_text": '"../bad"'}, tool_config)
                    assert invalid.startswith("Error"), invalid
                    assert (await agent.sandbox.filesystem(tool_config, "read", path=index))["content"] == before["content"]
                    preview = await agent.sandbox.filesystem(tool_config, "preview_edit", path=index, old_text='"01"', new_text='"02"')
                    changed = json.dumps({"chapters": ["03"]})
                    result = await agent.sandbox.run(tool_config, ["/usr/local/bin/python", "-I", "-c",
                        "import pathlib,sys;pathlib.Path(sys.argv[1]).write_text(sys.argv[2],encoding='utf-8')", index, changed])
                    assert result.error is None and result.exit_code == 0
                    # An intervening parent read must not authorize the old preview.
                    await agent.sandbox.filesystem(tool_config, "read", path=index)
                    try:
                        await agent.sandbox.filesystem(tool_config, "write", path=index, content=preview["content"], base_revision=preview["base_revision"])
                    except ValueError as error:
                        assert "after preview" in str(error)
                    else:
                        raise AssertionError("Stale preview overwrote a concurrent edit")
                    agent.max_iterations = 1
                    failed = runtime.start("检查生成结果", session, required_output="book")
                    await failed.wait()
                    assert failed.status == "failed"
                    assert (await store.get_book_catalog(book_id))["book_revision"] == 1
                    # Repair sources with the same normal file tools; no publish tool.
                    await agent.sandbox.filesystem(tool_config, "read", path=index)
                    restored = await agent.tools.execute("write_file", {"path": index, "content": before["content"]}, tool_config)
                    assert restored.startswith("Successfully"), restored
                    path = "/workspace/work/chapters/01/components/explanation.json"
                    await agent.sandbox.filesystem(tool_config, "read", path=path)
                    revised = json.dumps({"type": "RichText", "props": {"content": "修订后的可用正文"}, "children": []}, ensure_ascii=False)
                    assert (await agent.tools.execute("write_file", {"path": path, "content": revised}, tool_config)).startswith("Successfully")
                    original = store.save_book

                    async def crash_after_commit(*args, **kwargs):
                        await original(*args, **kwargs)
                        raise OSError("controlled exit after commit")

                    store.save_book = crash_after_commit
                    try:
                        await agent.process_direct("保存修订后的书", session, required_output="book")
                    except UserFacingError:
                        pass
                    else:
                        raise AssertionError("Commit-window failure was not exercised")
                    assert (await store.get_book_catalog(book_id))["book_revision"] == 2
                finally:
                    await runtime.close()
                    await agent.close()
            async with open_checkpointer(checkpoint) as saver:
                restored_provider = Author()
                store = LibraryStore(library_path)
                agent = last_agent = make_livingbook_agent(config, restored_provider, saver, store)
                assert await agent.resume_direct(session) == "书本已完成"
                assert restored_provider.calls == 0
                catalog = await store.get_book_catalog(book_id)
                assert catalog["book_revision"] == 2
                assert catalog["chapters"][0]["chapter_id"] == chapter_id
                assert catalog["chapters"][0]["version"] == 2
                binding = (await agent.inspect_state(session)).values["sandbox"]
                assert not agent.tools.has("publish_chapter")
                print("PASS: real file authoring/validation, large-file edit, preview CAS, invalid-book refusal, whole-book save, commit/restart dedup; no publish tool")
                print("Test source book retained: " + book_id + "; temporary DB/checkpoint removed after verification")
        finally:
            if last_agent:
                try:
                    await last_agent.sandbox.destroy(session, binding)
                finally:
                    await last_agent.close()


if __name__ == "__main__":
    run_async(check())
