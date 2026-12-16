"""真实挂载验收，不调用模型；保留测试书稿供检查，销毁本次工作沙箱。"""

import uuid

from chapterflow.config.loader import load_config
from chapterflow.livingbook.workspace import BookWorkspace, create_book
from chapterflow.sandbox.manager import SandboxManager
from chapterflow.session.checkpoint import run_async


async def check():
    settings = load_config()
    created = create_book(settings.storage_root, title="[挂载检查] " + uuid.uuid4().hex[:8], goal="验证持久书稿挂载")
    book = BookWorkspace(settings.storage_root, created["book_id"])
    session = created["session_key"]
    manager = SandboxManager(settings.sandbox, settings.workspace_path, storage_root=settings.storage_root)
    binding = None
    try:
        binding = await manager.prepare(session, None)
        config = {"configurable": {"thread_id": session, "sandbox": binding}}
        goal = await manager.filesystem(config, "read", path="/workspace/goal.md")
        await manager.filesystem(config, "write", path="/workspace/goal.md", content=goal["content"] + "（已编辑）")
        assert book.read("goal.md")["content"].endswith("（已编辑）")
        roadmap = await manager.filesystem(config, "read", path="/workspace/roadmap.md")
        await manager.filesystem(config, "write", path="/workspace/roadmap.md", content=roadmap["content"] + "\nmount-route")
        await manager.filesystem(config, "edit", path="/workspace/roadmap.md", old_text="mount-route", new_text="edited-route")
        assert "edited-route" in book.read("roadmap.md")["content"]
        # Internal program state is outside the mounted tree.
        result = await manager.run(config, ["/usr/local/bin/python", "-I", "-c",
            "import pathlib;assert not any((pathlib.Path('/workspace')/p).exists() for p in ['.state','.history','annotations','.book-id','context','author','published'])"])
        assert result.error is None and result.exit_code == 0
        await manager.filesystem(config, "write", path="/workspace/notes/mount.md", content="persistent")
        assert book.read("notes/mount.md")["content"] == "persistent"
        result = await manager.run(config, ["/usr/local/bin/python", "-I", "-c",
            "import pathlib;pathlib.Path('/workspace/notes/exec.md').write_text('from-exec')"])
        assert result.error is None and result.exit_code == 0
        assert book.read("notes/exec.md")["content"] == "from-exec"
        await manager.filesystem(config, "read", path="/workspace/notes/mount.md")
        current = book.read("notes/mount.md")
        book.write("notes/mount.md", "manual", expected_revision=current["revision"])
        try:
            await manager.filesystem(config, "write", path="/workspace/notes/mount.md", content="stale")
        except ValueError as error:
            assert "changed" in str(error)
        else:
            raise AssertionError("A stale author write overwrote a manual edit")
        await manager.destroy(session, binding)
        binding = None
        binding = await manager.prepare(session, None)
        config["configurable"]["sandbox"] = binding
        assert (await manager.filesystem(config, "read", path="/workspace/notes/mount.md"))["content"] == "manual"
        print("PASS: flat writable goal/roadmap/notes; private state excluded; tool and exec persistence; conflict detection; sandbox recreation")
    finally:
        if binding:
            await manager.destroy(session, binding)
        await manager.close()
        print(f"Test book retained for inspection: {created['book_id']}")


if __name__ == "__main__":
    run_async(check())
