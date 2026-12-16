import copy
import json
from pathlib import Path

import pytest

from chapterflow.livingbook.continuation import validate_book_continuation
from chapterflow.livingbook.database import LibraryError, LibraryStore
from chapterflow.livingbook.sources import assemble_book, assemble_local_book
from chapterflow.livingbook.workspace import BookWorkspace, create_book
from tests.fakes.book_sources import SourceSandbox, documents
from tests.unit.livingbook.test_learning_events import published


@pytest.mark.asyncio
async def test_append_rejects_retired_key_but_allows_replay_after_commit(tmp_path):
    store = LibraryStore(tmp_path / "library.sqlite")
    await store.setup()
    base, _ = await published(store)
    book_id = base["book_id"]
    second = {**base["chapters"][0], "source_key": "02"}
    two = {**base, "chapters": [*base["chapters"], second]}
    saved = await store.save_book(book_id, two, expected_revision=1, append_source_key="02")
    assert saved["chapters"][1]["version"] == 1
    assert await store.save_book(book_id, two, expected_revision=1, append_source_key="02") == saved
    await store.save_book(book_id, base, expected_revision=2)
    with pytest.raises(LibraryError, match="chapter_key_in_use"):
        await store.save_book(book_id, two, expected_revision=3, append_source_key="02")
    assert (await store.get_book_catalog(book_id))["book_revision"] == 3


@pytest.mark.asyncio
async def test_append_requires_original_content_order_and_one_new_chapter(tmp_path):
    store = LibraryStore(tmp_path / "library.sqlite")
    await store.setup()
    original, chapter = await published(store)
    snapshot = copy.deepcopy(original)
    new = copy.deepcopy(snapshot["chapters"][0])
    new["source_key"] = "02"
    new["content"]["title"] = "并发"
    snapshot["chapters"].append(new)
    assert await validate_book_continuation(store, original["book_id"], snapshot, [chapter]) == []
    for chapters in [[new], [new, snapshot["chapters"][0]], [*snapshot["chapters"], {**new, "source_key": "03"}]]:
        assert (await validate_book_continuation(store, original["book_id"], {**snapshot, "chapters": chapters}, [chapter]))[0]["code"] == "append_scope"
    snapshot["chapters"][0]["content"]["title"] = "误改旧章"
    assert (await validate_book_continuation(store, original["book_id"], snapshot, [chapter]))[0]["code"] == "existing_chapter_changed"


@pytest.mark.asyncio
async def test_local_assembly_matches_sandbox_and_rejects_link(tmp_path):
    create_book(tmp_path, title="异步", goal="学习", book_id="1" * 32)
    book = BookWorkspace(tmp_path, "1" * 32)
    for name, value in documents().items():
        path = book.directory / name.removeprefix("/workspace/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
    sandbox = SourceSandbox()
    remote = await assemble_book(sandbox, sandbox.config())
    local = await assemble_local_book(book)
    assert not local["issues"] and local["chapters"] == remote["chapters"]
    source = book.directory / "work/chapters/01/assessment.json"
    outside = Path(tmp_path) / "outside.json"
    source.replace(outside)
    try:
        source.symlink_to(outside)
    except OSError:
        pytest.skip("Host cannot create symbolic links")
    assert (await assemble_local_book(book))["issues"][0]["code"] == "source_unavailable"
