"""Port of DeepSeek Harness tool-todo (MIT, see LICENSE.deepseek-harness)."""

import json
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_core.tools.base import ArgsSchema
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from chapterflow.config.schema import TodoConfig, TodoReminderConfig

_HEAD = "Record and update a task list to plan multi-step work and show progress; skip it for trivial single-step tasks. Add one todo per concrete step before you start. "
_PARALLEL = "While work remains, keep the todos being worked on `in_progress`, several only when work runs in parallel. "
_SINGLE = "While work remains, keep exactly one todo `in_progress`. "
_TAIL = "Mark each todo `completed` as soon as it is done."
_PREFIX = "<system-reminder>\nAn open task list has remained unchanged while the work continued. Reconcile it with actual progress before proceeding when the list is still useful. Invoke `todo_write` with `todos` set to the entire replacement array: move finished work to `completed` as soon as it finishes, mark work currently underway `in_progress`, and leave later work `pending`. Rebuild the array when its items no longer match the task. If tracking adds no value, clear the recorded list with `todos: []`. Keep this maintenance note out of the response to the user.\n\nCurrent todo list:"
_NOTICE = "[todo items outside this excerpt omitted; rebuild or clear the list instead of guessing their contents]"
_SUFFIX = "</system-reminder>"


class Todo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(description="What the task is — a short imperative line.")
    status: Literal["pending", "in_progress", "completed"] = Field(
        description="pending (not started) | in_progress (now) | completed (done)."
    )


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    todos: list[Todo] = Field(description="The COMPLETE task list, replacing any previous list.")


class TodoWriteTool(BaseTool):
    name: str = "todo_write"
    description: str
    args_schema: ArgsSchema | None = Plan
    response_format: Literal["content", "content_and_artifact"] = "content_and_artifact"
    _parallel: bool = PrivateAttr()

    def __init__(self, policy: TodoConfig):
        super().__init__(description=_HEAD + (_PARALLEL if policy.allow_parallel_in_progress else _SINGLE) + _TAIL)
        self._parallel = policy.allow_parallel_in_progress

    def _run(self, todos, *, config: RunnableConfig):
        items = Plan(todos=todos).todos
        seen = set()
        for i, item in enumerate(items):
            item.content = item.content.strip()
            if not item.content:
                raise ValueError(f"todos[{i}].content must be a non-empty string")
            if item.content in seen:
                raise ValueError(f"todos[{i}].content duplicates {json.dumps(item.content, ensure_ascii=False)}")
            seen.add(item.content)
        active = sum(t.status == "in_progress" for t in items)
        if not self._parallel and active > 1:
            raise ValueError(f"at most one task may be in_progress (got {active})")
        if not config.get("configurable", {}).get("thread_id"):
            raise RuntimeError("todo_write requires an owning agent session")
        done = sum(t.status == "completed" for t in items)
        pending = len(items) - active - done
        text = f"Updated todo list: {pending} pending, {active} in progress, {done} completed."
        # Only content is serialized to the provider. The session owns the replayable event.
        return text, {"type": "todo/write", "todos": [t.model_dump() for t in items],
                      "counts": {"pending": pending, "inProgress": active, "completed": done}}


async def execute_todo(tool, call, config, on_progress):
    try:
        receipt = await tool.ainvoke({**call, "type": "tool_call"}, config=config)
    except (ValueError, RuntimeError) as exc:
        prefix = "Error: invalid arguments: " if isinstance(exc, ValueError) else "Error: "
        return ToolMessage(content=prefix + str(exc), status="error", name="todo_write", tool_call_id=call["id"])
    if on_progress is not None:
        on_progress("todo/write", todos=receipt.artifact["todos"], tool_call_id=call["id"])
    return receipt


def _written(message):
    if not isinstance(message, ToolMessage):
        return None
    if message.name == "todo_write" and isinstance(message.artifact, dict) and message.artifact.get("type") == "todo/write":
        return message.artifact["todos"]
    if message.name == "update_todos" and isinstance(message.content, str):
        # Legacy checkpoints predate the independent event. Do not rewrite their transcript.
        try:
            return [{"content": item["title"], "status": item["status"]} for item in json.loads(message.content)["todos"]]
        except (ValueError, TypeError, KeyError):
            return None
    return None


def latest_plan(messages):
    for message in reversed(messages):
        if isinstance(message, HumanMessage) and not message.additional_kwargs.get("chapterflow_internal"):
            break
        if (todos := _written(message)) is not None:
            return todos
    return None


def _length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def render_reminder(todos, limit: int) -> str:
    lines = [f'{i}. [{t["status"]}] {json.dumps(t["content"], ensure_ascii=False)}' for i, t in enumerate(todos, 1)]
    full = "\n".join([_PREFIX, *lines, _SUFFIX])
    if _length(full) <= limit:
        return full
    anchor = next(i for i, t in enumerate(todos) if t["status"] != "completed")
    remaining = limit - _length("\n".join([_PREFIX, _NOTICE, _SUFFIX]))
    kept = []

    def take(line: str, prepend=False):
        nonlocal remaining
        size = 1 + _length(line)
        if size > remaining:
            return False
        remaining -= size
        kept.insert(0 if prepend else len(kept), line)
        return True

    if take(lines[anchor]):
        before = lines[:anchor]
        if before and not take(before.pop(), True):
            before.clear()
        for line in lines[anchor + 1:]:
            if not take(line):
                break
        for line in reversed(before):
            if not take(line, True):
                break
    return "\n".join([_PREFIX, *kept, _NOTICE, _SUFFIX])


def due_reminder(messages, policy: TodoReminderConfig):
    """Unlike the dock, the reminder clock spans explicit user turns."""
    if not policy.enabled:
        return None
    steps = 0
    counted = False
    for message in reversed(messages):
        if isinstance(message, HumanMessage) and message.additional_kwargs.get("chapterflow_internal") == "todo-reminder":
            counted = True
        if not counted and isinstance(message, AIMessage):
            steps += 1
        if (todos := _written(message)) is not None:
            if steps >= policy.interval_steps and any(t["status"] != "completed" for t in todos):
                return HumanMessage(content=render_reminder(todos, policy.max_reminder_chars),
                                    additional_kwargs={"chapterflow_internal": "todo-reminder"})
            break
    return None
