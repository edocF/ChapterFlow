import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from chapterflow.config.schema import SandboxConfig
from chapterflow.sandbox.manager import SandboxManager


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["write", "edit", "preview_edit"])
async def test_no_read_required_for_first_modification(tmp_path, operation):
    manager = SandboxManager(SandboxConfig(), tmp_path)
    manager.run = AsyncMock(return_value=SimpleNamespace(
        error=None, logs=SimpleNamespace(stdout=[SimpleNamespace(text='{"revision":"saved"}')])
    ))
    config = {"configurable": {"thread_id": "livingbook:book"}}
    path = "/workspace/notes/existing.md"
    args = {"content": "new"} if operation == "write" else {"old_text": "old", "new_text": "new"}
    await manager.filesystem(config, operation, path=path, **args)
    payload = json.loads(manager.run.call_args.args[1][-1])
    assert not payload.get("check_revision") and "expected_revision" not in payload
    if operation != "preview_edit":
        await manager.filesystem(config, "write", path=path, content="later")
        assert json.loads(manager.run.call_args.args[1][-1])["expected_revision"] == "saved"


@pytest.mark.asyncio
async def test_author_tools_forward_last_read_revision(tmp_path):
    manager = SandboxManager(SandboxConfig(), tmp_path)
    replies = [
        {"content": "before", "revision": "old-hash"},
        {"written": 5, "revision": "new-hash"},
    ]
    payloads = []

    async def run(config, command, **kwargs):
        payloads.append(json.loads(command[-1]))
        return SimpleNamespace(error=None, logs=SimpleNamespace(stdout=[SimpleNamespace(text=json.dumps(replies.pop(0)))]))

    manager.run = run
    config = {"configurable": {"thread_id": "livingbook:" + "1" * 32}}
    await manager.filesystem(config, "read", path="/workspace/notes/a.md")
    await manager.filesystem(config, "write", path="/workspace/notes/a.md", content="after")
    assert payloads[1]["expected_revision"] == "old-hash"
    assert payloads[1]["check_revision"] is True


@pytest.mark.asyncio
async def test_failed_sandbox_has_no_local_write_fallback(tmp_path):
    manager = SandboxManager(SandboxConfig(), tmp_path)
    manager.run = AsyncMock(side_effect=RuntimeError("offline"))
    with pytest.raises(RuntimeError, match="offline"):
        await manager.filesystem({"configurable": {"thread_id": "livingbook:" + "1" * 32}}, "write", path="/workspace/notes/a.md", content="text")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_subagent_read_does_not_authorize_parent_overwrite(tmp_path):
    manager = SandboxManager(SandboxConfig(), tmp_path)
    replies = [{"content": "original", "revision": "parent-read"},
               {"content": "user changed", "revision": "child-read"},
               {"error": "File changed; read again"}]
    payloads = []

    async def run(config, command, **kwargs):
        payloads.append(json.loads(command[-1]))
        return SimpleNamespace(error=None, logs=SimpleNamespace(stdout=[SimpleNamespace(text=json.dumps(replies.pop(0)))]))

    manager.run = run
    parent = {"configurable": {"thread_id": "livingbook:" + "1" * 32}}
    child = {**parent, "metadata": {"agent_role": "subagent"}}
    path = "/workspace/notes/a.md"
    await manager.filesystem(parent, "read", path=path)
    await manager.filesystem(child, "read", path=path)
    with pytest.raises(ValueError):
        await manager.filesystem(parent, "write", path=path, content="stale")
    assert payloads[-1]["expected_revision"] == "parent-read"


@pytest.mark.asyncio
async def test_edit_preview_checks_read_revision_without_advancing_it(tmp_path):
    manager = SandboxManager(SandboxConfig(), tmp_path)
    replies = [{"content": "before", "revision": "old"},
               {"content": "after", "base_revision": "old"},
               {"written": 5, "revision": "new"}]
    payloads = []

    async def run(config, command, **kwargs):
        payloads.append(json.loads(command[-1]))
        return SimpleNamespace(error=None, logs=SimpleNamespace(stdout=[SimpleNamespace(text=json.dumps(replies.pop(0)))]))

    manager.run = run
    config = {"configurable": {"thread_id": "livingbook:" + "1" * 32}}
    path = "/workspace/work/book.json"
    await manager.filesystem(config, "read", path=path)
    await manager.filesystem(config, "preview_edit", path=path, old_text="before", new_text="after")
    await manager.filesystem(config, "write", path=path, content="after")
    assert payloads[1]["check_revision"] is True
    assert payloads[1]["expected_revision"] == payloads[2]["expected_revision"] == "old"
