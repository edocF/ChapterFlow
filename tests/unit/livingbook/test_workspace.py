import json
import os

import pytest

from chapterflow.livingbook.workspace import BookWorkspace, create_book, list_books


@pytest.fixture
def book(tmp_path):
    view = create_book(tmp_path, title="异步编程", goal="学会限制爬虫并发")
    return BookWorkspace(tmp_path, view["book_id"])


def test_create_book_and_minimal_view(book, tmp_path):
    view = book.view()
    assert view["goal"] == "学会限制爬虫并发"
    assert view["session_key"] == f'livingbook:{view["book_id"]}'
    assert view["nodes"] == view["chapters"] == []
    assert list_books(tmp_path)[0]["book_id"] == view["book_id"]
    assert sorted(p.name for p in book.directory.iterdir()) == ["goal.md", "notes", "roadmap.md", "work"]


def test_managed_write_detects_external_change_and_keeps_history(book):
    first = book.write("notes/understanding.md", "before", expected_revision=None)
    second = book.write("notes/understanding.md", "after", expected_revision=first["revision"])
    assert first["revision"] != second["revision"]
    assert any(p.read_text(encoding="utf-8") == "before" for p in (book.state_directory / "history").rglob("*.md"))
    (book.directory / "notes/understanding.md").write_text("manual", encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        book.write("notes/understanding.md", "overwrite", expected_revision=second["revision"])
    assert book.read("notes/understanding.md")["content"] == "manual"


@pytest.mark.parametrize("path", ["../other", "../goal.md", "/etc/passwd", "D:/secret", "\\\\server\\share", "notes/x:secret", "notes/NUL.md", "notes/a\\b.md", "notes/%2e%2e/x"])
def test_rejects_unsafe_paths(book, path):
    with pytest.raises(ValueError):
        book.read(path)


@pytest.mark.parametrize("path", ["published/fake.json", ".state/manifest.json", ".history/fake.md", "annotations/private.md"])
def test_author_write_cannot_overwrite_protected_files(book, path):
    with pytest.raises(ValueError):
        book.write(path, "forged", expected_revision=None)


def test_roadmap_indexes_shared_notes_and_removal_keeps_files(book):
    book.write("notes/async.md", "# 理解\n还需要练习", expected_revision=None)
    path = "roadmap.md"
    old = book.read(path)
    text = "---\nnodes:\n  - {id: intro, title: 基础, intent: 理解调度, notes: [notes/async.md]}\n  - {id: apply, title: 实践, intent: 控制并发, notes: [notes/async.md]}\n---\n# 路线\n"
    result = book.write(path, text, expected_revision=old["revision"])
    assert len(book.view()["nodes"]) == 2
    book.write(path, "---\nnodes: []\n---\n", expected_revision=result["revision"])
    assert book.read("notes/async.md")["content"].startswith("# 理解")


def test_invalid_manual_roadmap_is_readable_with_warning(book):
    (book.directory / "roadmap.md").write_text("broken", encoding="utf-8")
    assert book.view()["warnings"]
    assert book.read("roadmap.md")["content"] == "broken"


def test_missing_manual_roadmap_does_not_hide_book(book):
    (book.directory / "roadmap.md").unlink()
    view = book.view()
    assert view["goal"] == "学会限制爬虫并发"
    assert view["nodes"] == [] and view["warnings"]
    book.write("roadmap.md", "---\nnodes: []\n---\n", expected_revision=None)
    assert book.view()["warnings"] == []


@pytest.mark.skipif(os.name != "nt", reason="NTFS case-insensitive path behavior")
def test_case_variant_cannot_bypass_roadmap_validation(book):
    old = book.read("roadmap.md")
    with pytest.raises(ValueError, match="Roadmap"):
        book.write("Roadmap.md", "not valid YAML front matter", expected_revision=old["revision"])


def test_goal_revision(book):
    before = book.read("goal.md")
    book.update_goal("新的目标", expected_revision=before["revision"])
    assert book.view()["goal"] == "新的目标"
    with pytest.raises(ValueError, match="changed"):
        book.update_goal("旧版本覆盖", expected_revision=before["revision"])


def test_rejects_symlink_to_other_directory(book, tmp_path):
    target = tmp_path / "private"
    target.mkdir()
    (target / "secret.md").write_text("secret", encoding="utf-8")
    link = book.directory / "notes/link"
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        pytest.skip("Windows does not permit creating directory symlinks")
    with pytest.raises(ValueError):
        book.read("notes/link/secret.md")


@pytest.mark.skipif(os.name != "nt", reason="Windows junction behavior")
def test_rejects_windows_junction(book, tmp_path):
    winapi = pytest.importorskip("_winapi")
    target = tmp_path / "junction-target"
    target.mkdir()
    (target / "secret.md").write_text("secret", encoding="utf-8")
    link = book.directory / "notes/junction"
    try:
        winapi.CreateJunction(str(target), str(link))
    except OSError:
        pytest.skip("Windows execution sandbox does not permit creating junctions")
    try:
        with pytest.raises(ValueError):
            book.read("notes/junction/secret.md")
    finally:
        os.rmdir(link)
    assert (target / "secret.md").read_text(encoding="utf-8") == "secret"


def test_manifest_is_private_and_book_id_not_arbitrary_path(book, tmp_path):
    with pytest.raises(ValueError):
        BookWorkspace(tmp_path, "../another")
    manifest = json.loads((book.state_directory / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["book_id"] == book.book_id


@pytest.mark.parametrize("data", [b"x" * 262145, b"\xff\xfe\xfd"], ids=["oversized", "invalid-utf8"])
def test_unreadable_roadmap_is_warning(book, data):
    (book.directory / "roadmap.md").write_bytes(data)
    assert book.view()["warnings"]
    assert book._manifest()["book_id"] == book.book_id

