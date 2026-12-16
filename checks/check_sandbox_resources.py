"""真实 Skill/Memory 只读挂载检查；使用临时资料，不读取用户记忆正文。"""

import tempfile
import uuid
from pathlib import Path

from chapterflow.agent.context import ContextBuilder
from chapterflow.agent.tools.filesystem import (
    EditFileTool,
    ListDirTool,
    ReadFileTool,
    WriteFileTool,
)
from chapterflow.config.loader import load_config
from chapterflow.sandbox.manager import SandboxManager
from chapterflow.session.checkpoint import run_async


async def check():
    settings = load_config()
    runtime = settings.storage_root / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="resource-mount-check-", dir=runtime) as temporary:
        workspace = Path(temporary)
        skill = workspace / "skills" / "hello"  # overrides the builtin hello skill
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: hello\ndescription: Mount check\n---\ncustom-skill\n", encoding="utf-8")
        (skill / "helper.py").write_text("print('mounted-script-ok')\n", encoding="utf-8")
        for name in ("extra skill", ".hidden"):
            extra_skill = workspace / "skills" / name
            extra_skill.mkdir()
            (extra_skill / "SKILL.md").write_text("extra-skill", encoding="utf-8")
        builder = ContextBuilder(workspace)
        builder.memory.write_long_term("mounted-memory-check")
        manager = SandboxManager(settings.sandbox, workspace)
        session = "mount-check:" + uuid.uuid4().hex
        binding = None
        try:
            binding = await manager.prepare(session, None)
            config = {"configurable": {"thread_id": session, "sandbox": binding}}
            reader = ReadFileTool(manager=manager)
            for name in ("extra skill", ".hidden"):
                assert "extra-skill" in await reader.ainvoke({"path": f"/skills/{name}/SKILL.md"}, config)
            for path, content in [("/skills/hello/SKILL.md", "custom-skill"), ("/memory/MEMORY.md", "mounted-memory-check")]:
                assert content in await reader.ainvoke({"path": path}, config)
                assert (await WriteFileTool(manager=manager).ainvoke({"path": path, "content": "forbidden"}, config)).startswith("Error")
                assert (await EditFileTool(manager=manager).ainvoke({"path": path, "old_text": content, "new_text": "forbidden"}, config)).startswith("Error")
                # Exercise Linux mount enforcement too, bypassing file-tool validation.
                result = await manager.run(config, ["/usr/local/bin/python", "-I", "-c", "import pathlib,sys;pathlib.Path(sys.argv[1]).write_text('forbidden')", path])
                assert result.error is not None or result.exit_code != 0
                assert content in await reader.ainvoke({"path": path}, config)
            assert "hello" in await ListDirTool(manager=manager).ainvoke({"path": "/skills"}, config)
            assert "MEMORY.md" in await ListDirTool(manager=manager).ainvoke({"path": "/memory"}, config)
            result = await manager.run(config, ["/usr/local/bin/python", "-I", "/skills/hello/helper.py"])
            assert result.error is None and result.exit_code == 0
            assert "mounted-script-ok" in "".join(m.text for m in result.logs.stdout)
            assert (await WriteFileTool(manager=manager).ainvoke({"path": "/workspace/output.md", "content": "writable"}, config)).startswith("Successfully")
            assert "writable" in await reader.ainvoke({"path": "/workspace/output.md"}, config)
            # A source edit is visible through the directory mount without rebuilding.
            builder.memory.write_long_term("updated-memory-check")
            assert "updated-memory-check" in await reader.ainvoke({"path": "/memory/MEMORY.md"}, config)
            print("PASS: read_file/list_dir, skill override and scripts, live memory updates, read-only file tools and exec, writable workspace")
        finally:
            try:
                if binding:
                    await manager.destroy(session, binding)
            finally:
                await manager.close()


if __name__ == "__main__":
    run_async(check())
