"""本地正式书库：整书事务、稳定章节身份与不可变章节版本。"""

import hashlib
import json
import re
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite
from pydantic import ValidationError

from chapterflow.api.schemas.learning_events import LearningEventBatchRequest
from chapterflow.errors import UserFacingError
from chapterflow.livingbook.chapter_contract import validate_chapter
from chapterflow.livingbook.sources import KEY
from chapterflow.livingbook.workspace import _DEVICES

SCHEMA_VERSION = 2
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS books (
        book_id TEXT PRIMARY KEY, title TEXT NOT NULL,
        book_revision INTEGER NOT NULL CHECK(book_revision >= 0),
        content_hash TEXT, catalog_json TEXT NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS chapters (
        chapter_id TEXT PRIMARY KEY, book_id TEXT NOT NULL REFERENCES books(book_id),
        source_key TEXT NOT NULL, current_version INTEGER NOT NULL CHECK(current_version >= 1),
        UNIQUE(book_id, source_key))""",
    """CREATE TABLE IF NOT EXISTS chapter_versions (
        chapter_id TEXT NOT NULL REFERENCES chapters(chapter_id),
        version INTEGER NOT NULL CHECK(version >= 1), package_json TEXT NOT NULL,
        content_hash TEXT NOT NULL, created_at TEXT NOT NULL,
        PRIMARY KEY(chapter_id, version))""",
)
_EVENT_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS learning_event_batches (
        book_id TEXT NOT NULL REFERENCES books(book_id), input_id TEXT NOT NULL,
        request_hash TEXT NOT NULL, ack_json TEXT NOT NULL,
        PRIMARY KEY(book_id, input_id))""",
    """CREATE TABLE IF NOT EXISTS learning_events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        book_id TEXT NOT NULL, event_id TEXT NOT NULL, input_id TEXT NOT NULL,
        chapter_id TEXT NOT NULL, chapter_version INTEGER NOT NULL,
        event_json TEXT NOT NULL, content_hash TEXT NOT NULL, received_at TEXT NOT NULL,
        UNIQUE(book_id, event_id),
        FOREIGN KEY(book_id, input_id) REFERENCES learning_event_batches(book_id, input_id),
        FOREIGN KEY(chapter_id, chapter_version) REFERENCES chapter_versions(chapter_id, version))""",
    "CREATE INDEX IF NOT EXISTS learning_events_book_seq ON learning_events(book_id, seq)",
)


class LibraryError(UserFacingError):
    def __init__(self, code: str, **details):
        self.code = code
        self.details = details
        super().__init__(code)


def _json(value):
    result = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    result.encode("utf-8")
    return result


def _hash(value):
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


async def _one(db, query, parameters=()):
    async with db.execute(query, parameters) as cursor:
        return await cursor.fetchone()


async def _catalog(db, book_id):
    row = await _one(db, "SELECT * FROM books WHERE book_id=?", (book_id,))
    if row is None:
        return None
    return {"book_id": row["book_id"], "title": row["title"], "book_revision": row["book_revision"],
            "chapters": json.loads(row["catalog_json"])}


class LibraryStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    @asynccontextmanager
    async def _connection(self):
        async with aiosqlite.connect(str(self.path), timeout=5, isolation_level=None) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute("PRAGMA foreign_keys=ON")
            await db.execute("PRAGMA synchronous=FULL")
            try:
                yield db
            except BaseException:
                # COMMIT may already have run in SQLite's worker thread when cancellation
                # arrives. The queued rollback/close drains it before the Turn finishes.
                await db.rollback()
                raise

    async def setup(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with self._connection() as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("BEGIN IMMEDIATE")
            version = (await _one(db, "PRAGMA user_version"))[0]
            if version not in (0, 1, SCHEMA_VERSION):
                raise LibraryError("schema_version", version=version)
            for statement in (*_SCHEMA, *_EVENT_SCHEMA):
                await db.execute(statement)
            await db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            await db.commit()

    async def get_book_catalog(self, book_id: str) -> dict | None:
        async with self._connection() as db:
            return await _catalog(db, book_id)

    @staticmethod
    def _book_row(book):
        book_id, title = book.get("book_id"), book.get("title")
        if not isinstance(book_id, str) or not re.fullmatch(r"[a-f0-9]{32}", book_id) or not isinstance(title, str) or not title.strip():
            raise LibraryError("invalid_book")
        now = datetime.now(UTC).isoformat()
        return book_id, title, now, now

    _INSERT_BOOK = "INSERT OR IGNORE INTO books VALUES (?, ?, 0, NULL, '[]', ?, ?)"

    async def ensure_book(self, book: dict) -> dict:
        row = self._book_row(book)
        async with self._connection() as db:
            await db.execute(self._INSERT_BOOK, row)
            result = await _catalog(db, row[0])
            assert result is not None
            return result

    async def list_book_catalogs(self, manifests=()) -> list[dict]:
        async with self._connection() as db:
            if manifests:
                async with db.execute("SELECT book_id FROM books") as cursor:
                    known = {row[0] for row in await cursor.fetchall()}
                missing = [self._book_row(book) for book in manifests if book["book_id"] not in known]
                if missing:
                    await db.execute("BEGIN IMMEDIATE")
                    await db.executemany(self._INSERT_BOOK, missing)
                    await db.commit()
            async with db.execute("SELECT * FROM books ORDER BY created_at, book_id") as cursor:
                return [{"book_id": row["book_id"], "title": row["title"], "book_revision": row["book_revision"],
                         "chapters": json.loads(row["catalog_json"])} for row in await cursor.fetchall()]

    async def append_learning_events(self, book_id: str, request: dict) -> dict:
        try:
            # Reject non-finite/oversized JSON before Pydantic can coerce it.
            if len(_json(request).encode("utf-8")) > 1_048_576:
                raise ValueError
            batch = LearningEventBatchRequest.model_validate(request).model_dump(mode="json")
            ids = [item["event_id"] for item in batch["events"]]
            if len(set(ids)) != len(ids) or any(len(_json(item["payload"]).encode("utf-8")) > 8192 for item in batch["events"]):
                raise ValueError
            digest = _hash(batch)
        except (ValidationError, ValueError, TypeError, UnicodeError, RecursionError):
            raise LibraryError("invalid_event") from None
        async with self._connection() as db:
            await db.execute("BEGIN IMMEDIATE")
            if await _catalog(db, book_id) is None:
                raise LibraryError("book_not_found")
            previous = await _one(db, "SELECT * FROM learning_event_batches WHERE book_id=? AND input_id=?", (book_id, batch["input_id"]))
            if previous:
                if previous["request_hash"] != digest:
                    raise LibraryError("idempotency_conflict")
                return {**json.loads(previous["ack_json"]), "replayed": True}
            await db.execute("INSERT INTO learning_event_batches VALUES (?, ?, ?, '{}')", (book_id, batch["input_id"], digest))
            inserted = 0
            for item in batch["events"]:
                row = await _one(db, """SELECT v.package_json FROM chapter_versions v JOIN chapters c USING(chapter_id)
                    WHERE c.book_id=? AND c.chapter_id=? AND v.version=?""", (book_id, item["chapter_id"], item["chapter_version"]))
                if row is None:
                    raise LibraryError("invalid_event")
                if "interaction_id" in item:
                    package = json.loads(row[0])
                    interactions = {component.get("props", {}).get("interaction_id")
                                    for component in package["render_spec"]["elements"].values()
                                    if component["type"] not in {"Hint", "SynthesisTask"}}
                    if item["interaction_id"] not in interactions:
                        raise LibraryError("invalid_event")
                item_hash = _hash(item)
                existing = await _one(db, "SELECT content_hash FROM learning_events WHERE book_id=? AND event_id=?", (book_id, item["event_id"]))
                if existing:
                    if existing[0] != item_hash:
                        raise LibraryError("idempotency_conflict")
                    continue
                await db.execute("""INSERT INTO learning_events
                    (book_id,event_id,input_id,chapter_id,chapter_version,event_json,content_hash,received_at)
                    VALUES (?,?,?,?,?,?,?,?)""", (book_id, item["event_id"], batch["input_id"], item["chapter_id"],
                    item["chapter_version"], _json(item), item_hash, datetime.now(UTC).isoformat()))
                inserted += 1
            ack = {"input_id": batch["input_id"], "accepted_event_ids": ids, "inserted_count": inserted, "replayed": False}
            await db.execute("UPDATE learning_event_batches SET ack_json=? WHERE book_id=? AND input_id=?", (_json(ack), book_id, batch["input_id"]))
            await db.commit()
            return ack

    async def list_learning_events(self, book_id: str, *, after: int = 0, limit: int = 100, chapter_id: str | None = None) -> dict:
        if type(after) is not int or not 0 <= after <= 2**63 - 1 or type(limit) is not int or not 1 <= limit <= 200:
            raise LibraryError("invalid_cursor")
        async with self._connection() as db:
            if await _catalog(db, book_id) is None:
                raise LibraryError("book_not_found")
            async with db.execute("""SELECT seq,event_json,received_at FROM learning_events
                WHERE book_id=? AND seq>? AND (? IS NULL OR chapter_id=?) ORDER BY seq LIMIT ?""",
                (book_id, after, chapter_id, chapter_id, limit)) as cursor:
                rows = list(await cursor.fetchall())
            return {"events": [{**json.loads(row["event_json"]), "seq": row["seq"], "received_at": row["received_at"]} for row in rows],
                    "next_after": rows[-1]["seq"] if rows else after}

    async def read_chapter_events(self, book_id, chapter_id, version, *, after=0, through_seq=None, limit=200):
        if (type(version) is not int or not 1 <= version <= 2**63 - 1
            or type(after) is not int or not 0 <= after <= 2**63 - 1
            or type(limit) is not int or not 1 <= limit <= 200
            or through_seq is not None and (type(through_seq) is not int or not 0 <= through_seq <= 2**63 - 1)):
            raise LibraryError("invalid_feedback_reference")
        async with self._connection() as db:
            await db.execute("BEGIN")
            catalog = await _catalog(db, book_id)
            if catalog is None:
                raise LibraryError("book_not_found")
            row = await _one(db, """SELECT v.package_json FROM chapter_versions v JOIN chapters c USING(chapter_id)
                WHERE c.book_id=? AND c.chapter_id=? AND v.version=?""", (book_id, chapter_id, version))
            if row is None:
                raise LibraryError("chapter_not_found")
            if through_seq is None:
                through_seq = (await _one(db, "SELECT COALESCE(MAX(seq),0) FROM learning_events WHERE book_id=?", (book_id,)))[0]
            elif through_seq and await _one(db, "SELECT 1 FROM learning_events WHERE book_id=? AND seq=?", (book_id, through_seq)) is None:
                raise LibraryError("invalid_feedback_reference")
            async with db.execute("""SELECT seq,event_json FROM learning_events WHERE book_id=? AND chapter_id=?
                AND chapter_version=? AND seq>? AND seq<=? ORDER BY seq LIMIT ?""",
                (book_id, chapter_id, version, after, through_seq, limit + 1)) as cursor:
                rows = list(await cursor.fetchall())
            page = rows[:limit]
            return {"chapter": json.loads(row[0]), "book_revision": catalog["book_revision"],
                    "is_current_version": any(c["chapter_id"] == chapter_id and c["version"] == version for c in catalog["chapters"]),
                    "through_seq": through_seq, "events": [{**json.loads(r["event_json"]), "seq": r["seq"]} for r in page],
                    "next_after": page[-1]["seq"] if page else after, "has_more": len(rows) > limit}

    async def get_chapter(self, book_id: str, chapter_id: str, *, version: int | None = None) -> dict | None:
        if version is not None and (type(version) is not int or not 1 <= version <= 2**63 - 1):
            raise LibraryError("invalid_version")
        async with self._connection() as db:
            row = await _one(db, """SELECT v.package_json FROM chapter_versions v
                JOIN chapters c ON c.chapter_id=v.chapter_id
                WHERE c.book_id=? AND c.chapter_id=? AND v.version=COALESCE(?, c.current_version)""",
                (book_id, chapter_id, version))
            return json.loads(row[0]) if row is not None else None

    async def save_book(self, book_id: str, snapshot: dict, *, expected_revision: int, append_source_key: str | None = None) -> dict:
        if not re.fullmatch(r"[a-f0-9]{32}", book_id) or snapshot.get("book_id") != book_id:
            raise LibraryError("invalid_book", message="Book identity mismatch")
        if type(expected_revision) is not int or expected_revision < 0:
            raise LibraryError("invalid_book", message="Invalid base revision")
        title = snapshot.get("title")
        chapters = snapshot.get("chapters")
        if snapshot.get("issues") or not isinstance(title, str) or not title.strip() or not isinstance(chapters, list) or not chapters:
            raise LibraryError("invalid_book", message="A complete book is required")
        # Freeze caller-owned dictionaries before any I/O; saves use exactly the checked snapshot.
        try:
            content = json.loads(_json({"title": title, "chapters": chapters}))
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise LibraryError("invalid_book", message="Invalid JSON book") from None
        seen = set()
        for chapter in content["chapters"]:
            key = chapter.get("source_key") if isinstance(chapter, dict) else None
            package = chapter.get("content") if isinstance(chapter, dict) else None
            if not isinstance(key, str) or not re.fullmatch(KEY, key) or key.upper() in _DEVICES or key in seen or not isinstance(package, dict):
                raise LibraryError("invalid_book", message="Invalid or duplicate chapter key")
            seen.add(key)
            if "chapter_id" in package or "version" in package:
                raise LibraryError("invalid_book", message="Chapter identity is assigned by code")
            issues = validate_chapter({**package, "chapter_id": "validation-only", "version": 1})
            if issues:
                raise LibraryError("invalid_book", source_key=key, issues=issues)
        digest = _hash(content)
        async with self._connection() as db:
            await db.execute("BEGIN IMMEDIATE")
            current = await _one(db, "SELECT book_revision, content_hash FROM books WHERE book_id=?", (book_id,))
            if current is not None and current["content_hash"] == digest and (
                append_source_key is None or current["book_revision"] == expected_revision + 1
            ):
                catalog = await _catalog(db, book_id)
                assert catalog is not None
                await db.commit()
                return catalog
            revision = current["book_revision"] if current is not None else 0
            if revision != expected_revision:
                raise LibraryError("version_conflict", expected_revision=expected_revision, current_revision=revision)
            if append_source_key is not None and await _one(
                db, "SELECT 1 FROM chapters WHERE book_id=? AND source_key=?", (book_id, append_source_key)
            ) is not None:
                raise LibraryError("chapter_key_in_use", source_key=append_source_key)
            now = datetime.now(UTC).isoformat()
            if current is None:
                await db.execute("INSERT INTO books VALUES (?, ?, 0, NULL, '[]', ?, ?)", (book_id, title, now, now))
            catalog = []
            for chapter in content["chapters"]:
                key, package = chapter["source_key"], chapter["content"]
                chapter_hash = _hash(package)
                previous = await _one(db, """SELECT c.chapter_id, c.current_version, v.content_hash
                    FROM chapters c JOIN chapter_versions v
                    ON v.chapter_id=c.chapter_id AND v.version=c.current_version
                    WHERE c.book_id=? AND c.source_key=?""", (book_id, key))
                chapter_id = previous["chapter_id"] if previous else uuid.uuid4().hex
                version = previous["current_version"] if previous else 0
                if previous is None or previous["content_hash"] != chapter_hash:
                    version += 1
                    final_package = {**package, "chapter_id": chapter_id, "version": version}
                    issues = validate_chapter(final_package)
                    if issues:
                        raise LibraryError("invalid_book", source_key=key, issues=issues)
                    if previous is None:
                        await db.execute("INSERT INTO chapters VALUES (?, ?, ?, ?)", (chapter_id, book_id, key, version))
                    await db.execute("INSERT INTO chapter_versions VALUES (?, ?, ?, ?, ?)",
                                     (chapter_id, version, _json(final_package), chapter_hash, now))
                    await db.execute("UPDATE chapters SET current_version=? WHERE chapter_id=?", (version, chapter_id))
                catalog.append({"source_key": key, "chapter_id": chapter_id, "version": version,
                                "title": package["title"], "learning_goal": package["learning_goal"],
                                "estimated_minutes": package["estimated_minutes"]})
            await db.execute("UPDATE books SET title=?, book_revision=?, content_hash=?, catalog_json=?, updated_at=? WHERE book_id=?",
                             (title, revision + 1, digest, _json(catalog), now, book_id))
            result = await _catalog(db, book_id)
            assert result is not None
            await db.commit()
            return result
