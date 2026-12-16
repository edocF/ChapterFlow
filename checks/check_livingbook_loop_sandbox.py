"""Run from the repository root: python -m checks.check_livingbook_loop_sandbox."""

import shlex
import uuid

from langchain_core.messages import AIMessage, ToolMessage

from chapterflow.config import load_config
from chapterflow.session.checkpoint import run_async
from checks.check_livingbook_loop_live import run_cases, write_json
from tests.integration.test_book_completion import Provider
from tests.integration.test_livingbook_adaptive_loop import chapter_sources, write_sources


async def check():
    config = load_config()
    run_id = "sandbox-" + uuid.uuid4().hex[:8]
    root = config.storage_root / "acceptance" / "task10" / run_id
    root.mkdir(parents=True)
    if config.sandbox.host_storage_root:
        config.sandbox.host_storage_root = config.sandbox.host_storage_root.rstrip("/") + "/acceptance/task10/" + run_id
    config.storage.root = root
    config.checkpoint.sqlite_path = None
    data = chapter_sources()
    prefix = "/workspace/work/chapters/01/components/"
    data[prefix + "root.json"]["children"].append("explain")
    data[prefix + "explain.json"] = {"type": "ShortAnswer", "props": {
        "interaction_id": "q2", "prompt": "解释等待时另一任务如何继续。"}, "children": []}
    data["/workspace/notes/a.md"] = "挂载验收的学习观察"
    data["/workspace/goal.md"] = "检查挂载后仍能保存书和反馈。"
    data["/workspace/roadmap.md"] = "---\nnodes: []\n---\n\n# 挂载验收"
    probe = """from pathlib import Path
w = Path('/workspace')
assert not any((w / p).exists() for p in ('state', 'library.sqlite', 'runtime', '.env'))
assert (w / 'notes/a.md').is_file()
for d in ('/skills/livingbook', '/memory'):
    try:
        (Path(d) / 'task10-write-probe').write_text('probe')
    except OSError:
        pass
    else:
        raise RuntimeError('unexpected write permission')
print('task10 mounts pass')
"""

    async def probe_mounts(_):
        return AIMessage(content="", tool_calls=[{"name": "exec", "id": "mount-check", "args": {
            "command": f"python -I -c {shlex.quote(probe)}"}}])

    async def first_final(kwargs):
        message = next(m for m in kwargs["messages"] if isinstance(m, ToolMessage) and m.tool_call_id == "mount-check")
        assert "task10 mounts pass" in str(message.content), message.content
        return AIMessage(content="第一章完成。")

    async def next_chapter(kwargs):
        assert any('"evaluation":"incorrect"' in str(m.content) for m in kwargs["messages"])
        return AIMessage(content="", tool_calls=[{"name": "read_file", "id": "read-current-index", "args": {"path": "/workspace/work/book.json"}}])

    async def write_next(_):
        return write_sources(chapter_sources("02", "等待期间的任务交替"))

    provider = Provider([write_sources(data), probe_mounts, first_final, next_chapter, write_next, AIMessage(content="第二章完成。")])
    report = {"cases": {}}
    await run_cases(config, provider, root, ["A"], report)
    write_json(root / "report.json", report)
    assert report["cases"]["A"]["status"] == "saved", report
    print(f"PASS: real mounted files, private state isolation and two saved chapters. {root}")


if __name__ == "__main__":
    run_async(check())
