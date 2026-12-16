import copy
import sqlite3
import uuid

import pytest

from chapterflow.livingbook.database import LibraryError, LibraryStore
from chapterflow.livingbook.sources import assemble_book
from tests.fakes.book_sources import SourceSandbox, documents


async def published(store):
    data = documents()
    prefix = "/workspace/work/chapters/01/"
    data[prefix + "components/root.json"]["children"].append("question")
    data[prefix + "components/question.json"] = {"type": "ChoiceQuestion", "props": {
        "interaction_id": "q1", "prompt": "选择", "selection": "single",
        "options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}]}, "children": []}
    data[prefix + "assessment.json"] = {"q1": {"kind": "choice", "correct_option_ids": ["a"], "explanation": "A"}}
    sandbox = SourceSandbox(data)
    snapshot = await assemble_book(sandbox, sandbox.config())
    catalog = await store.save_book(snapshot["book_id"], snapshot, expected_revision=0)
    return snapshot, catalog["chapters"][0]


def event(chapter, **changes):
    return {"event_id": uuid.uuid4().hex, "type": "answer_submitted", "occurred_at": "2026-12-02T00:00:00Z",
            "chapter_id": chapter["chapter_id"], "chapter_version": chapter["version"],
            "interaction_id": "q1", "attempt": 1, "payload": {"selected": ["a"]}, **changes}


def batch(*events):
    return {"input_id": str(uuid.uuid4()), "events": list(events)}


@pytest.mark.asyncio
async def test_event_batch_is_durable_idempotent_and_uses_server_sequence(tmp_path):
    path = tmp_path / "library.sqlite"
    store = LibraryStore(path)
    await store.setup()
    source, chapter = await published(store)
    answer = event(chapter)
    feedback = event(chapter, type="chapter_feedback_submitted", payload={"difficulty": "hard"})
    del feedback["interaction_id"], feedback["attempt"]
    request = batch(answer, feedback)
    first = await store.append_learning_events(source["book_id"], request)
    assert first["inserted_count"] == 2
    replay = await LibraryStore(path).append_learning_events(source["book_id"], request)
    assert replay["replayed"] and replay["accepted_event_ids"] == first["accepted_event_ids"]
    rows = await store.list_learning_events(source["book_id"], after=0, limit=1)
    assert len(rows["events"]) == 1 and rows["events"][0]["event_id"] == answer["event_id"]
    remaining = await store.list_learning_events(source["book_id"], after=rows["next_after"])
    assert [item["event_id"] for item in remaining["events"]] == [feedback["event_id"]]
    assert remaining["events"][0]["payload"] == {"difficulty": "hard"}
    assert (await store.append_learning_events(source["book_id"], batch(answer)))["inserted_count"] == 0


@pytest.mark.asyncio
async def test_changed_batch_or_event_rolls_back_the_entire_new_batch(tmp_path):
    store = LibraryStore(tmp_path / "library.sqlite")
    await store.setup()
    source, chapter = await published(store)
    original = event(chapter)
    request = batch(original)
    await store.append_learning_events(source["book_id"], request)
    conflicting = copy.deepcopy(request)
    conflicting["events"][0]["payload"] = {"selected": ["b"]}
    with pytest.raises(LibraryError, match="idempotency_conflict"):
        await store.append_learning_events(source["book_id"], conflicting)
    with pytest.raises(LibraryError, match="idempotency_conflict"):
        await store.append_learning_events(source["book_id"], batch(event(chapter), conflicting["events"][0]))
    assert len((await store.list_learning_events(source["book_id"]))["events"]) == 1
    with sqlite3.connect(store.path) as db:
        assert db.execute("SELECT COUNT(*) FROM learning_event_batches").fetchone()[0] == 1


@pytest.mark.asyncio
async def test_old_version_accepted_but_cross_book_and_unknown_interaction_rejected(tmp_path):
    store = LibraryStore(tmp_path / "library.sqlite")
    await store.setup()
    source, chapter = await published(store)
    source["chapters"][0]["content"]["title"] = "修订"
    await store.save_book(source["book_id"], source, expected_revision=1)
    assert (await store.append_learning_events(source["book_id"], batch(event(chapter))))["inserted_count"] == 1
    await store.ensure_book({"book_id": "2" * 32, "title": "另一本"})
    for book_id, request in [("2" * 32, batch(event(chapter))),
                             (source["book_id"], batch(event(chapter, interaction_id="missing"))),
                             (source["book_id"], batch(event(chapter, chapter_version=99)))]:
        with pytest.raises(LibraryError, match="invalid_event"):
            await store.append_learning_events(book_id, request)


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["local", "payload", "duplicate", "nonfinite", "version_overflow"])
async def test_invalid_event_input_has_no_side_effects(tmp_path, fault):
    store = LibraryStore(tmp_path / "library.sqlite")
    await store.setup()
    source, chapter = await published(store)
    item = event(chapter)
    if fault == "local":
        item["type"] = "answer_changed"
    elif fault == "payload":
        item["payload"] = {"text": "x" * 8193}
    elif fault == "nonfinite":
        item["payload"] = {"score": float("nan")}
    elif fault == "version_overflow":
        item["chapter_version"] = 2**63
    request = batch(item, item) if fault == "duplicate" else batch(item)
    with pytest.raises(LibraryError, match="invalid_event"):
        await store.append_learning_events(source["book_id"], request)
    assert (await store.list_learning_events(source["book_id"]))["events"] == []


@pytest.mark.asyncio
async def test_storage_rejects_oversized_sqlite_parameters(tmp_path):
    store = LibraryStore(tmp_path / "library.sqlite")
    await store.setup()
    source, chapter = await published(store)
    with pytest.raises(LibraryError, match="invalid_cursor"):
        await store.list_learning_events(source["book_id"], after=2**63)
    with pytest.raises(LibraryError, match="invalid_version"):
        await store.get_chapter(source["book_id"], chapter["chapter_id"], version=2**63)


@pytest.mark.asyncio
async def test_v1_upgrade_preserves_chapters_and_zero_book_registration_is_nondestructive(tmp_path):
    path = tmp_path / "library.sqlite"
    store = LibraryStore(path)
    await store.setup()
    source, chapter = await published(store)
    # Reproduce the schema-v1 state: the three existing content tables and their data.
    with sqlite3.connect(path) as db:
        db.executescript("DROP TABLE IF EXISTS learning_events; DROP TABLE IF EXISTS learning_event_batches; PRAGMA user_version=1;")
    await LibraryStore(path).setup()
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 2
    assert (await store.get_chapter(source["book_id"], chapter["chapter_id"]))["title"] == "事件循环"
    kept = await store.ensure_book({"book_id": source["book_id"], "title": "不得覆盖"})
    assert kept["book_revision"] == 1 and kept["title"] == "学习异步"
    empty = await store.ensure_book({"book_id": "3" * 32, "title": "新书"})
    assert empty["book_revision"] == 0 and empty["chapters"] == []
