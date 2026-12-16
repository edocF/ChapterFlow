"""Small real authoring documents shared by Livingbook integration checks."""

import hashlib
import json
from types import SimpleNamespace


def documents(key="01", text="解释事件循环"):
    prefix = f"/workspace/work/chapters/{key}"
    return {
        "/workspace/work/book.json": {"chapters": [key]},
        f"{prefix}/chapter.json": {
            "schema_version": "chapter-package-v1", "title": "事件循环",
            "learning_goal": "理解调度", "estimated_minutes": 5, "root": "root",
            "sources": [], "handoff": {"summary": "理解基本调度", "next_focus": "并发"},
        },
        f"{prefix}/components/root.json": {"type": "ChapterRoot", "props": {}, "children": ["explanation"]},
        f"{prefix}/components/explanation.json": {"type": "RichText", "props": {"content": text}, "children": []},
        f"{prefix}/assessment.json": {},
    }


class SourceSandbox:
    def __init__(self, data=None):
        self.files = {p: json.dumps(v, ensure_ascii=False) for p, v in (documents() if data is None else data).items()}
        self.session = "livingbook:" + "1" * 32

    def book(self, session):
        if session != self.session:
            return None
        return SimpleNamespace(book_id="1" * 32, _manifest=lambda: {"book_id": "1" * 32, "title": "学习异步", "session_key": self.session})

    async def filesystem(self, config, operation, **args):
        path = args["path"]
        if operation == "read":
            if path not in self.files:
                raise FileNotFoundError(path)
            content = self.files[path]
            return {"content": content, "revision": hashlib.sha256(content.encode()).hexdigest()}
        if operation == "list":
            prefix = path.rstrip("/") + "/"
            return {"entries": [{"name": p[len(prefix):], "type": "file"} for p in sorted(self.files) if p.startswith(prefix) and "/" not in p[len(prefix):]], "truncated": False}
        raise AssertionError(operation)

    def config(self):
        return {"configurable": {"thread_id": self.session}}
