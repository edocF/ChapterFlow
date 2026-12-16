"""书本文件组织、受限路径与托管保存；Agent 经挂载访问公开目录。"""

import hashlib
import json
import os
import re
import tempfile
import threading
import uuid
from pathlib import Path
from weakref import WeakValueDictionary

import yaml

_LOCKS: WeakValueDictionary = WeakValueDictionary()
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}\Z")
_DEVICES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)), *(f"LPT{i}" for i in range(10))}
_MAX_TEXT = 262_144


def _revision(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _native_path(path: Path) -> Path:
    if os.name == "nt" and not str(path).startswith("\\\\?\\"):
        absolute = str(path.absolute())
        return Path("\\\\?\\UNC\\" + absolute[2:] if absolute.startswith("\\\\") else "\\\\?\\" + absolute)
    return path


def _atomic_write(path: Path, content: str) -> None:
    path = _native_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".save-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _linked(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


class BookWorkspace:
    def __init__(self, root: Path, book_id: str):
        if not re.fullmatch(r"[a-f0-9]{32}", book_id):
            raise ValueError("Invalid book_id")
        self.book_id = book_id
        self.root = _native_path(root.resolve())
        self.directory = self.root / "books" / book_id
        self.state_directory = self.root / "state" / book_id
        if _linked(self.root / "books") or _linked(self.directory):
            raise ValueError("Linked book directories are not allowed")
        if not self.directory.is_dir():
            raise FileNotFoundError("Book does not exist")
        if _linked(self.root / "state") or _linked(self.state_directory):
            raise ValueError("Linked private book state is not allowed")
        if any((self.directory / name).exists() or _linked(self.directory / name)
               for name in ("context", "author", "published", ".state", ".history", "annotations", ".book-id")):
            raise ValueError("Legacy or private book paths must be moved outside the public workspace before mounting")

    def _lock(self):
        key = str(self.directory)
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock

    def _path(self, path: str, *, writable=False) -> Path:
        parts = path.split("/")
        if not path or any(
            not part or part in {".", ".."} or any(c in part for c in "\\:%\x00")
            or part.endswith((".", " ")) or part.split(".")[0].upper() in _DEVICES
            for part in parts
        ):
            raise ValueError("Use a book-relative path without traversal or special names")
        category = parts[0].casefold()
        if category not in {"goal.md", "roadmap.md", "notes", "work"} or (category in {"goal.md", "roadmap.md"} and len(parts) != 1):
            raise ValueError("Private book files are not exposed")
        if writable and not (category in {"goal.md", "roadmap.md"} or category in {"notes", "work"} and len(parts) > 1):
            raise ValueError("Only goal, roadmap, notes and work documents may be written")
        current = self.directory
        if _linked(current):
            raise ValueError("Linked book directories are not allowed")
        for part in parts:
            current /= part
            if _linked(current):
                raise ValueError("Linked paths are not allowed")
        if not current.resolve().is_relative_to(self.directory.resolve()):
            raise ValueError("Path leaves this book")
        return current

    def read(self, path: str) -> dict:
        file = self._path(path)
        if not file.is_file():
            raise FileNotFoundError(path)
        if file.stat().st_size > _MAX_TEXT:
            raise ValueError("File exceeds the 256 KiB text limit")
        # newline='' preserves the bytes used for external-edit detection on Windows.
        with file.open(encoding="utf-8", newline="") as stream:
            content = stream.read(_MAX_TEXT + 1)
        return {"path": path, "content": content, "revision": _revision(content)}

    def list_dir(self, path: str, *, limit: int = 500) -> list[dict]:
        directory = self._path(path)
        return [
            {"name": p.name, "type": "link" if _linked(p) else "dir" if p.is_dir() else "file"}
            for p in sorted(directory.iterdir())[:limit]
        ]

    def _save(self, path: str, content: str, expected_revision: str | None) -> dict:
        if len(content.encode("utf-8")) > _MAX_TEXT:
            raise ValueError("File exceeds the 256 KiB text limit")
        file = self._path(path)
        if file.exists():
            before = self.read(path)
            if before["revision"] != expected_revision:
                raise ValueError("File changed; read it again before saving")
            history = self.state_directory / "history" / f"{uuid.uuid4().hex}{file.suffix}"
            if _linked(history.parent):
                raise ValueError("Linked history directory is not allowed")
            _atomic_write(history, before["content"])
        elif expected_revision is not None:
            raise ValueError("File changed or was removed; read it again")
        _atomic_write(file, content)
        return {"path": path, "content": content, "revision": _revision(content)}

    def write(self, path: str, content: str, *, expected_revision: str | None) -> dict:
        with self._lock():
            self._path(path, writable=True)
            if self._path(path) == self._path("roadmap.md"):
                self.parse_roadmap(content)
            return self._save(path, content, expected_revision)

    def update_goal(self, content: str, *, expected_revision: str) -> dict:
        if not content.strip():
            raise ValueError("Goal must not be empty")
        with self._lock():
            return self._save("goal.md", content, expected_revision)

    def parse_roadmap(self, content: str) -> list[dict]:
        lines = content.splitlines()
        if not lines or lines[0] != "---" or "---" not in lines[1:]:
            raise ValueError("Roadmap requires YAML front matter with nodes")
        end = lines.index("---", 1)
        try:
            data = yaml.safe_load("\n".join(lines[1:end]))
        except (yaml.YAMLError, RecursionError):
            raise ValueError("Roadmap YAML is invalid") from None
        if not isinstance(data, dict) or not isinstance(data.get("nodes"), list):
            raise ValueError("Roadmap nodes must be a list")
        seen = set()
        for node in data["nodes"]:
            if not isinstance(node, dict) or any(
                not isinstance(node.get(key), str) or not node[key].strip()
                for key in ("id", "title", "intent")
            ):
                raise ValueError("Roadmap nodes require id, title and intent")
            if not _ID.fullmatch(node["id"]) or node["id"] in seen:
                raise ValueError("Roadmap node IDs must be unique and readable")
            node["title"].encode("utf-8")
            node["intent"].encode("utf-8")
            seen.add(node["id"])
            if not isinstance(node.get("notes"), list):
                raise ValueError("Roadmap notes must be a list")
            for note in node["notes"]:
                if not isinstance(note, str) or not note.startswith("notes/") or not note.endswith(".md"):
                    raise ValueError("Note references must be notes/*.md paths")
                if not self._path(note).is_file():
                    raise ValueError(f"Note reference does not exist: {note}")
        # YAML extras may contain aliases, cycles or non-JSON objects. They remain
        # in the editable Markdown but are not part of the public node contract.
        return [{key: node[key] for key in ("id", "title", "intent", "notes")} for node in data["nodes"]]

    def _manifest(self) -> dict:
        manifest_path = self.state_directory / "manifest.json"
        if _linked(manifest_path.parent) or _linked(manifest_path):
            raise ValueError("Linked manifest is not allowed")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except RecursionError:
            raise ValueError("Book manifest is too deeply nested") from None
        if not isinstance(manifest, dict):
            raise ValueError("Book manifest must be an object")
        if manifest.get("book_id") != self.book_id or manifest.get("session_key") != f"livingbook:{self.book_id}":
            raise ValueError("Book manifest identity does not match directory")
        if not isinstance(manifest.get("title"), str) or not manifest["title"].strip():
            raise ValueError("Book title is missing")
        manifest["title"].encode("utf-8")
        return manifest

    def view(self) -> dict:
        manifest = self._manifest()
        warnings = []
        roadmap = {"content": ""}
        try:
            roadmap = self.read("roadmap.md")
            nodes = self.parse_roadmap(roadmap["content"])
        except (OSError, UnicodeError, ValueError) as error:
            nodes = []
            warnings.append(str(error))
        goal = self.read("goal.md")
        return {**manifest, "chapters": [], "goal": goal["content"], "goal_revision": goal["revision"],
                "roadmap": roadmap["content"], "nodes": nodes, "warnings": warnings}


def create_book(root: Path, *, title: str, goal: str = "", book_id: str | None = None) -> dict:
    if not title.strip():
        raise ValueError("Book title must not be empty")
    root = _native_path(root.resolve())
    if _linked(root / "books") or _linked(root / "state"):
        raise ValueError("Linked books directory is not allowed")
    book_id = book_id or uuid.uuid4().hex
    if not re.fullmatch(r"[a-f0-9]{32}", book_id):
        raise ValueError("Invalid book_id")
    directory = root / "books" / book_id
    directory.mkdir(parents=True, exist_ok=False)
    for name in ("notes", "work/chapters", "work/research"):
        (directory / name).mkdir(parents=True, exist_ok=True)
    initial_goal = goal if goal.strip() else f"# {title.strip()}\n\n（尚未明确学习目标，将在对话中逐步确定。）\n"
    _atomic_write(directory / "goal.md", initial_goal)
    _atomic_write(directory / "roadmap.md", "---\nnodes: []\n---\n\n# 路线说明\n")
    state = root / "state" / book_id
    for name in ("history", "annotations"):
        (state / name).mkdir(parents=True, exist_ok=True)
    manifest = {"book_id": book_id, "title": title, "session_key": f"livingbook:{book_id}"}
    _atomic_write(state / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


def scan_books(root: Path) -> dict:
    books = _native_path(root.resolve()) / "books"
    if _linked(books):
        raise ValueError("Linked books directory is not allowed")
    result = []
    warnings = []
    if books.exists():
        for directory in sorted(books.iterdir()):
            if not re.fullmatch(r"[a-f0-9]{32}", directory.name):
                continue
            try:
                manifest = BookWorkspace(root, directory.name)._manifest()
                result.append({key: manifest[key] for key in ("book_id", "title", "session_key")})
            except (OSError, UnicodeError, ValueError, TypeError, AttributeError):
                warnings.append({"book_id": directory.name, "code": "workspace_unavailable"})
    return {"books": result, "warnings": warnings}


def list_books(root: Path) -> list[dict]:
    return scan_books(root)["books"]
