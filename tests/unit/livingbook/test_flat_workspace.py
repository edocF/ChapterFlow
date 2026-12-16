from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from chapterflow.config.schema import SandboxConfig
from chapterflow.livingbook.workspace import BookWorkspace, create_book
from chapterflow.sandbox.manager import SandboxManager


def test_flat_book_contains_only_public_documents(tmp_path):
    created = create_book(tmp_path, title="异步", goal="理解调度")
    book = BookWorkspace(tmp_path, created["book_id"])
    assert sorted(p.name for p in book.directory.iterdir()) == ["goal.md", "notes", "roadmap.md", "work"]
    state = tmp_path / "state" / book.book_id
    assert (state / "manifest.json").is_file()
    assert (state / "history").is_dir()
    assert (state / "annotations").is_dir()
    assert book.read("goal.md")["content"] == "理解调度"


def test_flat_workspace_is_mounted_read_write_without_private_state(tmp_path):
    created = create_book(tmp_path, title="异步", goal="理解调度")
    manager = SandboxManager(SandboxConfig(), tmp_path, storage_root=tmp_path)
    volumes = manager.volumes(created["session_key"])
    assert (volumes[0].mount_path, volumes[0].read_only) == ("/workspace", False)
    assert all(v.read_only for v in volumes[1:])
    assert all("/state/" not in v.host.path for v in volumes)
    assert volumes[0].host.path.endswith("/books/" + created["book_id"])


def test_private_paths_cannot_accidentally_be_mounted(tmp_path):
    created = create_book(tmp_path, title="异步", goal="理解调度")
    book = BookWorkspace(tmp_path, created["book_id"])
    (book.directory / ".state").mkdir(exist_ok=True)
    with pytest.raises(ValueError, match="private|Private"):
        SandboxManager(SandboxConfig(), tmp_path, storage_root=tmp_path).volumes(created["session_key"])


def test_atomic_roadmap_replacement_preserves_directory_mount_binding(tmp_path):
    created = create_book(tmp_path, title="异步", goal="理解调度")
    book = BookWorkspace(tmp_path, created["book_id"])
    manager = SandboxManager(SandboxConfig(), tmp_path, storage_root=tmp_path)
    before = manager.metadata(created["session_key"])
    original = book.read("roadmap.md")
    book.write("roadmap.md", original["content"] + "新说明", expected_revision=original["revision"])
    assert manager.metadata(created["session_key"]) == before


@pytest.mark.asyncio
async def test_reset_accepts_own_environment_after_mount_configuration_changed(tmp_path):
    created = create_book(tmp_path, title="异步", goal="理解调度")
    gateway = SimpleNamespace(kill=AsyncMock())
    manager = SandboxManager(SandboxConfig(), tmp_path, storage_root=tmp_path, gateway=gateway)
    metadata = manager.metadata(created["session_key"])
    gateway.info = AsyncMock(return_value=SimpleNamespace(id="old", metadata=metadata))
    manager.settings = SandboxConfig(host_storage_root="/different/host/root")
    assert manager.metadata(created["session_key"]) != metadata
    await manager.destroy(created["session_key"], {"id": "old"})
    gateway.kill.assert_awaited_once_with("old")
