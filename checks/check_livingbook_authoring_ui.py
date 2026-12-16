"""Isolated browser fixture: real UI/HTTP/AgentLoop, controlled model, no paid API calls.

Run: .conda/python.exe -m checks.check_livingbook_authoring_ui
Open the printed URL. Clicking Generate exercises actual progress and book completion.
"""

import asyncio
import json
import re
import uuid
from pathlib import Path

import uvicorn
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from chapterflow.api.app import create_app
from chapterflow.config import Config
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from chapterflow.livingbook.sources import assemble_book
from chapterflow.livingbook.workspace import create_book
from chapterflow.runtime.runner import AgentRuntime
from tests.integration.test_book_completion import Provider
from tests.integration.test_book_http import HttpBookSandbox


async def main():
    root = Path(".superpowers/tmp/authoring-ui") / uuid.uuid4().hex
    cfg = Config(storage={"root": str(root.resolve())}, agents={"defaults": {"workspace": str(root.resolve() / "harness")}}, _env_file=None)
    manifest = create_book(cfg.storage_root, title="交互与进度验收", goal="通过并发实验理解参数与结果")
    book_id = manifest["book_id"]
    sandbox = HttpBookSandbox(cfg.storage_root)
    sandbox.session = f"livingbook:{book_id}"
    guide = await asyncio.to_thread(Path("chapterflow/skills/livingbook/references/authoring.md").read_text, encoding="utf-8")
    demo = json.loads(re.findall(r"```json\s*\n(.*?)\n```", guide, re.DOTALL)[-1])
    sandbox.files["/workspace/work/chapters/01/components/experiment.json"] = json.dumps(demo, ensure_ascii=False)
    sandbox.files["/workspace/work/chapters/01/components/root.json"] = json.dumps({"type": "ChapterRoot", "props": {}, "children": ["explanation", "experiment", "boundary"]})
    sandbox.files["/workspace/work/chapters/01/components/boundary.json"] = json.dumps({"type": "InteractiveDemo", "props": {
        "title": "隔离边界检查", "height": 200,
        "html": "<p id='text'></p><button id='navigate'>测试外部跳转</button>",
        "css": 'p::after{content:"</style>"}',
        "javascript": 'document.getElementById("text").textContent="</script> 是文本";document.getElementById("navigate").onclick=()=>{location.href="http://127.0.0.1:8028/blocked"};',
    }, "children": []}, ensure_ascii=False)
    sandbox.files["/workspace/work/chapters/01/components/explanation.json"] = json.dumps({"type": "RichText", "props": {"content": '改变并发数，先预测结果，再操作。\n\n```python\nimport asyncio\nprint("ready")\n```'}, "children": []})
    store = LibraryStore(cfg.library_path)
    await store.setup()
    snapshot = await assemble_book(sandbox, sandbox.config())
    assert not snapshot["issues"], snapshot["issues"]
    await store.save_book(book_id, snapshot, expected_revision=0)

    async def first(_):
        await asyncio.sleep(2)
        return AIMessage(content="先核对当前章节，再校验保存。", tool_calls=[{"id": "read-1", "name": "read_file", "args": {"path": "/workspace/work/book.json"}}])

    async def final(_):
        await asyncio.sleep(3)
        return AIMessage(content="本章实验和代码已就绪。")

    agent = make_livingbook_agent(cfg, Provider([first, final] * 20), InMemorySaver(), store, sandbox=sandbox)
    app = create_app(config=cfg, runtime=AgentRuntime(agent))
    print(f"Browser fixture (isolated data, NO paid calls): http://127.0.0.1:8027/#book={book_id}", flush=True)
    await uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8027, log_level="warning")).serve()


if __name__ == "__main__":
    asyncio.run(main())
