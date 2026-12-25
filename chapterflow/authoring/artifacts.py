"""Atomic stage artifact persistence and selective checkpoint invalidation."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Literal, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

AuthoringStage = Literal[
    "research",
    "architect",
    "author",
    "interactive",
    "review",
]

STAGE_ORDER: tuple[AuthoringStage, ...] = (
    "research",
    "architect",
    "author",
    "interactive",
    "review",
)

_WINDOWS_RESERVED_DEVICES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(10)),
        *(f"LPT{i}" for i in range(10)),
    }
)


def _is_linked(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _validate_segment(segment: str, *, label: str) -> str:
    if (
        not segment
        or segment in {".", ".."}
        or any(ch in segment for ch in "/\\:\x00")
        or segment.endswith((".", " "))
        or segment.split(".")[0].upper() in _WINDOWS_RESERVED_DEVICES
    ):
        raise ValueError(f"Invalid {label}: {segment!r}")
    return segment


class ArtifactStore:
    """Persists chapter authoring artifacts atomically with stage-level invalidation."""

    def __init__(self, root: Path, book_id: str, chapter_key: str) -> None:
        safe_book_id = _validate_segment(book_id, label="book_id")
        safe_chapter_key = _validate_segment(chapter_key, label="chapter_key")
        self.root = root.resolve()
        self.book_id = safe_book_id
        self.chapter_key = safe_chapter_key
        books_dir = (self.root / "books").resolve()
        self.base_dir = (
            books_dir / safe_book_id / "authoring" / safe_chapter_key
        ).resolve()
        if not self.base_dir.is_relative_to(books_dir):
            raise ValueError("Artifact directory escapes books root")

    def _resolve_path(self, name: str) -> Path:
        if not name or name.startswith("/") or any(ch in name for ch in "\\:\x00"):
            raise ValueError(f"Invalid artifact path: {name!r}")
        parts = name.split("/")
        for part in parts:
            _validate_segment(part, label="artifact path segment")

        current = self.base_dir
        for part in parts:
            if current.exists() and _is_linked(current):
                raise ValueError(f"Linked directory not allowed in artifact path: {current}")
            current = current / part
        if current.exists() and _is_linked(current):
            raise ValueError(f"Linked file not allowed in artifact path: {current}")

        resolved = current.resolve()
        if resolved == self.base_dir or not resolved.is_relative_to(self.base_dir):
            raise ValueError(f"Artifact path escapes chapter directory: {name!r}")
        return resolved

    def save_json(self, name: str, model: BaseModel) -> Path:
        """Atomically serialize and save a Pydantic model as JSON."""
        target = self._resolve_path(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = model.model_dump_json(indent=2)
        fd, temp_name = tempfile.mkstemp(prefix=".save-", suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, target)
        finally:
            Path(temp_name).unlink(missing_ok=True)
        return target

    def load_json(self, name: str, cls: type[T]) -> T | None:
        """Load and validate a JSON artifact, returning None if absent."""
        target = self._resolve_path(name)
        if not target.is_file():
            return None
        return cls.model_validate_json(target.read_text(encoding="utf-8"))

    def invalidate_from(
        self,
        stage: AuthoringStage,
        *,
        section_ids: set[str] | None = None,
        component_ids: set[str] | None = None,
    ) -> list[str]:
        """Remove artifacts from `stage` onward, supporting targeted section/component resets."""
        if stage not in STAGE_ORDER:
            raise ValueError(f"Unknown authoring stage: {stage!r}")

        removed: list[str] = []

        def _remove_rel(rel: str) -> None:
            target = self._resolve_path(rel)
            if target.is_file():
                target.unlink()
                removed.append(rel)

        def _remove_glob(subdir: str) -> None:
            sub_path = self.base_dir / subdir
            if not sub_path.is_dir():
                return
            for entry in sorted(sub_path.glob("*.json")):
                rel = f"{subdir}/{entry.name}"
                _remove_rel(rel)

        if stage == "author" and section_ids is not None:
            for sid in sorted(section_ids):
                safe_sid = _validate_segment(sid, label="section_id")
                _remove_rel(f"sections/{safe_sid}.json")
            _remove_rel("candidate_chapter.json")
            _remove_rel("review_report.json")
            return sorted(removed)

        if stage == "interactive" and component_ids is not None:
            for cid in sorted(component_ids):
                safe_cid = _validate_segment(cid, label="component_id")
                _remove_rel(f"interactive/{safe_cid}.json")
            _remove_rel("candidate_chapter.json")
            _remove_rel("review_report.json")
            return sorted(removed)

        start_index = STAGE_ORDER.index(stage)
        for active_stage in STAGE_ORDER[start_index:]:
            if active_stage == "research":
                _remove_rel("research_brief.json")
            elif active_stage == "architect":
                _remove_rel("chapter_script.json")
            elif active_stage == "author":
                _remove_glob("sections")
                _remove_rel("assessment_draft.json")
            elif active_stage == "interactive":
                _remove_glob("interactive")
            elif active_stage == "review":
                _remove_rel("candidate_chapter.json")
                _remove_rel("review_report.json")

        return sorted(removed)
