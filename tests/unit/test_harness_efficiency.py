from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage

from chapterflow.agent.skills import SkillsLoader
from chapterflow.agent.user_input import UserInput
from chapterflow.livingbook.database import LibraryStore
from chapterflow.livingbook.service import BookService


def test_catalog_isolates_bad_metadata_and_refreshes_changed_files(tmp_path, monkeypatch):
    loader = SkillsLoader(tmp_path, tmp_path / "builtin")
    file = tmp_path / "skills" / "example" / "SKILL.md"
    file.parent.mkdir(parents=True)
    file.write_text("---\ndescription: original\n---", encoding="utf-8")
    bad = tmp_path / "skills" / "broken" / "SKILL.md"
    bad.parent.mkdir()
    bad.write_text('---\nmetadata: {"nanobot":{"requires":["python"]}}\n---', encoding="utf-8")
    reads = []
    read = Path.read_text

    def counted(path, *args, **kwargs):
        reads.append(path)
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted)
    for _ in range(2):
        summary = loader.build_skills_summary()
        assert "original" in summary and "broken" not in summary
        assert [s["name"] for s in loader.list_skills()] == ["example"]
    assert reads.count(file) == 1
    file.write_text("---\ndescription: updated text\n---", encoding="utf-8")
    assert "updated text" in loader.build_skills_summary()


def test_history_never_copies_message_suffixes():
    class History(list):
        def __getitem__(self, index):
            assert not isinstance(index, slice)
            return super().__getitem__(index)

    messages = History([AIMessage(content="ok")] * 100)
    assert UserInput.history(SimpleNamespace(snapshot=SimpleNamespace(values={"messages": messages}))) == {}


@pytest.mark.asyncio
async def test_messages_read_one_snapshot_without_raw_lookup(tmp_path):
    snapshot = SimpleNamespace(values={}, interrupts=(), next=())
    read = AsyncMock(return_value=snapshot)
    raw = AsyncMock()
    agent = SimpleNamespace(graph=SimpleNamespace(aget_state=read), inspect_state=read,
                            checkpointer=SimpleNamespace(aget_tuple=raw), _run_config=lambda s: {})
    agent.user_input = UserInput(agent)
    library = SimpleNamespace(get_book_catalog=AsyncMock(return_value={}))
    service = BookService(tmp_path, library, SimpleNamespace(agent=agent), None)
    await service.messages("a" * 32, limit=20, before_message_id=None)
    read.assert_awaited_once()
    raw.assert_not_awaited()


@pytest.mark.asyncio
async def test_shelf_recovers_missing_books_in_one_connection(tmp_path, monkeypatch):
    store = LibraryStore(tmp_path / "library.db")
    await store.setup()
    books = [{"book_id": str(i) * 32, "title": str(i)} for i in range(3)]
    monkeypatch.setattr("chapterflow.livingbook.service.scan_books", lambda root: {"books": books, "warnings": []})
    service = BookService(tmp_path, store, SimpleNamespace(agent=object()), None)
    connections = []
    connect = store._connection

    def counted():
        connections.append(1)
        return connect()

    monkeypatch.setattr(store, "_connection", counted)
    for _ in range(2):
        connections.clear()
        assert len((await service.list())["books"]) == 3
        assert len(connections) == 1
