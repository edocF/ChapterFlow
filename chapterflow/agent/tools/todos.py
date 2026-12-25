"""Todo 读取兼容（write_todos + 历史 todo_write/update_todos）。"""

import ast
import json
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, ToolMessage


def _coerce_todo_list(raw: Any) -> list[dict[str, str]] | None:
    if not isinstance(raw, list):
        return None
    items: list[dict[str, str]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            return None
        content = entry.get("content")
        status = entry.get("status")
        if not isinstance(content, str) or not isinstance(status, str):
            return None
        items.append({"content": content, "status": status})
    return items


def extract_todos_from_tool_call(args: Any) -> list[dict[str, str]] | None:
    if isinstance(args, dict):
        return _coerce_todo_list(args.get("todos"))
    return None


def _written(message: BaseMessage) -> list[dict[str, str]] | None:
    if not isinstance(message, ToolMessage):
        return None
    if message.name == "write_todos" and isinstance(message.content, str):
        prefix = "Updated todo list to "
        if message.content.startswith(prefix):
            payload = message.content[len(prefix) :].strip()
            try:
                return _coerce_todo_list(ast.literal_eval(payload))
            except (ValueError, SyntaxError):
                return None
    if message.name == "todo_write" and isinstance(message.artifact, dict) and message.artifact.get("type") == "todo/write":
        return _coerce_todo_list(message.artifact.get("todos"))
    if message.name == "update_todos" and isinstance(message.content, str):
        # Legacy checkpoints predate write_todos. Do not rewrite their transcript.
        try:
            return [{"content": item["title"], "status": item["status"]} for item in json.loads(message.content)["todos"]]
        except (ValueError, TypeError, KeyError):
            return None
    return None


def latest_plan(messages: list[BaseMessage]) -> list[dict[str, str]] | None:
    for message in reversed(messages):
        if isinstance(message, HumanMessage) and not message.additional_kwargs.get("chapterflow_internal"):
            break
        if (todos := _written(message)) is not None:
            return todos
    return None
