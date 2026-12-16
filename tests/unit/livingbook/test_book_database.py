import asyncio
import copy
import sqlite3
import threading
from contextlib import asynccontextmanager

import pytest

from chapterflow.livingbook.database import LibraryError, LibraryStore
from chapterflow.livingbook.sources import assemble_book
from tests.fakes.book_sources import SourceSandbox


async def fixture_book():
    sandbox = SourceSandbox()
    snapshot = await assemble_book(sandbox, sandbox.config())
    return snapshot


@pytest.mark.asyncio
async def test_whole_book_is_durable_and_same_content_does_not_increment(tmp_path):
    path = tmp_path / "library.sqlite"
    store = LibraryStore(path)
    await store.setup()
    source = await fixture_book()
    first = await store.save_book(source["book_id"], source, expected_revision=0)
    assert first["book_revision"] == 1
    chapter = first["chapters"][0]
    assert len(chapter["chapter_id"]) == 32 and chapter["version"] == 1
    reopened = LibraryStore(path)
    assert await reopened.save_book(source["book_id"], source, expected_revision=0) == first
    package = await reopened.get_chapter(source["book_id"], chapter["chapter_id"])
    assert package["render_spec"]["elements"]["explanation"]["props"]["content"] == "解释事件循环"
    assert await reopened.get_chapter("2" * 32, chapter["chapter_id"]) is None


@pytest.mark.asyncio
async def test_changed_chapters_reorder_and_removal_preserve_history(tmp_path):
    store = LibraryStore(tmp_path / "library.sqlite")
    await store.setup()
    source = await fixture_book()
    second_chapter = copy.deepcopy(source["chapters"][0])
    second_chapter["source_key"] = "02"
    source["chapters"].append(second_chapter)
    first = await store.save_book(source["book_id"], source, expected_revision=0)
    original = first["chapters"][0]
    source["chapters"][0]["content"]["title"] = "修订第一章"
    source["chapters"].reverse()
    updated = await store.save_book(source["book_id"], source, expected_revision=1)
    assert [chapter["source_key"] for chapter in updated["chapters"]] == ["02", "01"]
    assert [chapter["version"] for chapter in updated["chapters"]] == [1, 2]
    assert updated["chapters"][1]["chapter_id"] == original["chapter_id"]
    source["chapters"].pop()
    removed = await store.save_book(source["book_id"], source, expected_revision=2)
    assert len(removed["chapters"]) == 1
    assert (await store.get_chapter(source["book_id"], original["chapter_id"], version=1))["title"] == "事件循环"


@pytest.mark.asyncio
async def test_failed_later_insert_rolls_back_entire_book(tmp_path):
    path = tmp_path / "library.sqlite"
    store = LibraryStore(path)
    await store.setup()
    source = await fixture_book()
    previous = await store.save_book(source["book_id"], source, expected_revision=0)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TRIGGER reject_version BEFORE INSERT ON chapter_versions BEGIN SELECT RAISE(ABORT, 'test failure'); END")
    source["chapters"][0]["content"]["title"] = "should rollback"
    with pytest.raises(sqlite3.IntegrityError):
        await store.save_book(source["book_id"], source, expected_revision=1)
    assert await store.get_book_catalog(source["book_id"]) == previous


@pytest.mark.asyncio
async def test_invalid_whole_book_and_stale_base_cannot_replace_good_book(tmp_path):
    store = LibraryStore(tmp_path / "library.sqlite")
    await store.setup()
    source = await fixture_book()
    previous = await store.save_book(source["book_id"], source, expected_revision=0)
    changed = copy.deepcopy(source)
    changed["chapters"][0]["content"]["title"] = "stale"
    with pytest.raises(LibraryError, match="version_conflict"):
        await store.save_book(source["book_id"], changed, expected_revision=0)
    changed["chapters"][0]["content"]["render_spec"]["root"] = "missing"
    with pytest.raises(LibraryError, match="invalid_book"):
        await store.save_book(source["book_id"], changed, expected_revision=1)
    assert await store.get_book_catalog(source["book_id"]) == previous


@pytest.mark.asyncio
async def test_concurrent_different_books_from_same_base_have_one_winner(tmp_path):
    store = LibraryStore(tmp_path / "library.sqlite")
    await store.setup()
    source = await fixture_book()
    other = copy.deepcopy(source)
    other["chapters"][0]["content"]["title"] = "other"
    outcomes = await asyncio.gather(
        store.save_book(source["book_id"], source, expected_revision=0),
        store.save_book(source["book_id"], other, expected_revision=0), return_exceptions=True)
    assert sum(isinstance(item, LibraryError) for item in outcomes) == 1
    assert (await store.get_book_catalog(source["book_id"]))["book_revision"] == 1


@pytest.mark.asyncio
async def test_cancelled_save_waits_for_database_cleanup_and_does_not_partially_commit(tmp_path):
    path = tmp_path / "library.sqlite"
    store = LibraryStore(path)
    await store.setup()
    source = await fixture_book()
    lock = sqlite3.connect(path, timeout=5, isolation_level=None)
    try:
        lock.execute("BEGIN IMMEDIATE")
        task = asyncio.create_task(store.save_book(source["book_id"], source, expected_revision=0))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.sleep(0.01)
        lock.rollback()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        lock.close()
    assert await store.get_book_catalog(source["book_id"]) is None
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM chapter_versions").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_future_schema_rejected_and_database_contains_no_receipt_table(tmp_path):
    path = tmp_path / "library.sqlite"
    store = LibraryStore(path)
    await store.setup()
    with sqlite3.connect(path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert tables == {"books", "chapters", "chapter_versions", "learning_event_batches", "learning_events", "sqlite_sequence"}
        db.execute("PRAGMA user_version = 99")
    with pytest.raises(LibraryError, match="schema_version"):
        await store.setup()


@pytest.mark.asyncio
async def test_cancel_inside_active_transaction_rolls_back_whole_book(tmp_path):
    path = tmp_path / "library.sqlite"
    store = LibraryStore(path)
    await store.setup()
    source = await fixture_book()
    entered, release = threading.Event(), threading.Event()

    def pause_save():
        entered.set()
        release.wait(timeout=5)
        return 0

    original = store._connection

    @asynccontextmanager
    async def connection():
        async with original() as db:
            await db.create_function("pause_save", 0, pause_save)
            yield db

    store._connection = connection
    with sqlite3.connect(path) as db:
        db.execute("CREATE TRIGGER pause_version BEFORE INSERT ON chapter_versions BEGIN SELECT pause_save(); END")
    task = asyncio.create_task(store.save_book(source["book_id"], source, expected_revision=0))
    try:
        assert await asyncio.wait_for(asyncio.to_thread(entered.wait, 3), timeout=4)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
        if not task.done():
            await task
    assert await store.get_book_catalog(source["book_id"]) is None
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM chapter_versions").fetchone()[0] == 0
