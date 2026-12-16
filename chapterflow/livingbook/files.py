"""现有文件工具的书稿后端：先检查完整候选，再由沙箱原子保存。"""

import json

from chapterflow.livingbook.sources import is_source_path, validate_source
from chapterflow.sandbox.policy import normalize_task_path


class BookFiles:
    def __init__(self, manager):
        self.manager = manager

    async def filesystem(self, config, operation, **arguments):
        session = (config or {}).get("configurable", {}).get("thread_id", "")
        path = normalize_task_path(arguments["path"], read_only=operation in {"read", "list"})
        if not session.startswith("livingbook:") or operation not in {"write", "edit"} or not is_source_path(path):
            return await self.manager.filesystem(config, operation, **arguments)
        preview = None
        if operation == "edit":
            preview = await self.manager.filesystem(config, "preview_edit", **arguments)
            content = preview["content"]
        else:
            content = arguments["content"]
        issues = validate_source(path, content)
        if issues:
            raise ValueError(json.dumps({"issues": issues}, ensure_ascii=False))
        if preview is None:
            return await self.manager.filesystem(config, "write", path=path, content=content)
        # Commit the original small patch, not the full candidate (up to 256 KiB).
        # The explicit base proves it produces exactly the candidate checked above.
        return await self.manager.filesystem(config, "edit", **arguments, base_revision=preview["base_revision"])
