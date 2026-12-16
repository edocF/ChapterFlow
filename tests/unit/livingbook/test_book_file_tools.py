import hashlib
import json
from types import SimpleNamespace

import pytest

from chapterflow.config.schema import SandboxConfig
from chapterflow.livingbook.files import BookFiles
from chapterflow.sandbox.manager import SandboxManager
from tests.fakes.book_sources import SourceSandbox


class EditableSandbox(SourceSandbox):
    def __init__(self):
        super().__init__()
        self.revisions = {}
        self.race = False
        self.refresh_after_race = False

    async def filesystem(self, config, operation, **args):
        path = args["path"]
        content = self.files.get(path)
        current = hashlib.sha256(content.encode()).hexdigest() if content is not None else None
        if operation == "read":
            result = await super().filesystem(config, operation, **args)
            self.revisions[path] = result["revision"]
            return result
        if operation in {"write", "edit", "preview_edit"}:
            if path in self.revisions and self.revisions[path] != current:
                raise ValueError("File changed")
            if "base_revision" in args and args["base_revision"] != current:
                raise ValueError("File changed after preview")
            if operation == "write":
                self.files[path] = args["content"]
                self.revisions[path] = hashlib.sha256(args["content"].encode()).hexdigest()
                return {"revision": self.revisions[path]}
            if content.count(args["old_text"]) != 1:
                raise ValueError("old_text must match exactly once")
            candidate = content.replace(args["old_text"], args["new_text"], 1)
            if operation == "edit":
                self.files[path] = candidate
                self.revisions[path] = hashlib.sha256(candidate.encode()).hexdigest()
                return {"revision": self.revisions[path], "line": 1, "added": 1, "removed": 1, "snippet_start": 1, "snippet": candidate.splitlines()}
            if self.race:
                self.files[path] = '{"external":"edit"}'
                if self.refresh_after_race:
                    self.revisions[path] = hashlib.sha256(self.files[path].encode()).hexdigest()
            return {"content": candidate, "base_revision": current, "line": 1, "added": 1, "removed": 1, "snippet_start": 1, "snippet": candidate.splitlines()}
        raise AssertionError(operation)


@pytest.mark.asyncio
async def test_invalid_write_or_edit_preserves_original_file():
    sandbox = EditableSandbox()
    adapter = BookFiles(sandbox)
    config = sandbox.config()
    path = "/workspace/work/book.json"
    original = await sandbox.filesystem(config, "read", path=path)
    for operation, args in [("write", {"content": '{"chapters":[]}'}),
                            ("edit", {"old_text": '"01"', "new_text": '"../bad"'})]:
        with pytest.raises(ValueError, match="issues"):
            await adapter.filesystem(config, operation, path=path, **args)
        assert sandbox.files[path] == original["content"]


@pytest.mark.asyncio
async def test_edit_checks_complete_candidate_and_cas_rejects_external_change():
    sandbox = EditableSandbox()
    adapter = BookFiles(sandbox)
    config = sandbox.config()
    path = "/workspace/work/book.json"
    await adapter.filesystem(config, "edit", path=path, old_text='"01"', new_text='"02"')
    assert json.loads(sandbox.files[path]) == {"chapters": ["02"]}
    sandbox.race = True
    with pytest.raises(ValueError, match="changed"):
        await adapter.filesystem(config, "edit", path=path, old_text='"02"', new_text='"03"')
    assert sandbox.files[path] == '{"external":"edit"}'


@pytest.mark.asyncio
async def test_replace_existing_book_index_without_prior_read():
    sandbox = EditableSandbox()
    path = "/workspace/work/book.json"
    assert path in sandbox.files and not sandbox.revisions
    content = json.dumps({"chapters": ["02", "03"]})
    await BookFiles(sandbox).filesystem(sandbox.config(), "write", path=path, content=content)
    assert sandbox.files[path] == content


@pytest.mark.asyncio
async def test_ordinary_text_files_keep_original_write_behavior():
    sandbox = EditableSandbox()
    await BookFiles(sandbox).filesystem(sandbox.config(), "write", path="/workspace/work/research/note.md", content="not JSON")
    assert sandbox.files["/workspace/work/research/note.md"] == "not JSON"


@pytest.mark.asyncio
async def test_preview_base_cannot_be_replaced_by_an_interleaved_parent_read():
    sandbox = EditableSandbox()
    config = sandbox.config()
    path = "/workspace/work/book.json"
    await sandbox.filesystem(config, "read", path=path)
    sandbox.race = sandbox.refresh_after_race = True
    with pytest.raises(ValueError, match="changed"):
        await BookFiles(sandbox).filesystem(config, "edit", path=path, old_text='"01"', new_text='"02"')
    assert sandbox.files[path] == '{"external":"edit"}'


@pytest.mark.asyncio
async def test_small_edit_of_large_source_does_not_send_full_file_as_tool_input(tmp_path):
    manager = SandboxManager(SandboxConfig(), tmp_path)
    original = json.dumps({"type": "RichText", "props": {"content": "x" * 70_000 + "old_marker"}})
    candidate = original.replace("old_marker", "new_marker")
    replies = [{"content": original, "revision": "base"},
               {"content": candidate, "base_revision": "base", "line": 1, "added": 1, "removed": 1, "snippet_start": 1, "snippet": ["new_marker"]},
               {"revision": "saved", "line": 1, "added": 1, "removed": 1, "snippet_start": 1, "snippet": ["new_marker"]}]

    async def run(config, command, **kwargs):
        return SimpleNamespace(error=None, logs=SimpleNamespace(stdout=[SimpleNamespace(text=json.dumps(replies.pop(0)))]))

    manager.run = run
    config = {"configurable": {"thread_id": "livingbook:" + "1" * 32}}
    path = "/workspace/work/chapters/01/components/explanation.json"
    await manager.filesystem(config, "read", path=path)
    result = await BookFiles(manager).filesystem(config, "edit", path=path, old_text="old_marker", new_text="new_marker")
    assert result["revision"] == "saved"
    assert result["snippet"] == ["new_marker"]
