"""Project completed tool batches without changing the checkpoint transcript."""

import json
from collections.abc import Awaitable, Callable

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_core.tools.base import ArgsSchema
from langgraph.types import StateSnapshot
from pydantic import BaseModel, Field, PrivateAttr

from chapterflow.config.schema import ToolFoldingConfig

FOLDABLE = {"web_search", "image_search", "web_fetch", "deep_search", "read_file", "list_dir", "exec", "write_file", "edit_file"}


def _size(text: str) -> int:
    # Heuristic for mixed English, code and CJK. No network tokenizer required.
    return (len(text.encode("utf-8")) + 3) // 4


def _estimate(messages: list[BaseMessage]) -> int | None:
    added = 0
    for message in reversed(messages):
        if isinstance(message, AIMessage) and message.usage_metadata:
            return message.usage_metadata["total_tokens"] + added
        if isinstance(message, HumanMessage) and not message.additional_kwargs.get("chapterflow_internal"):
            break
        added += _size(str(message.content)) + 8
    return None


def _eligible(message: BaseMessage) -> bool:
    if not isinstance(message, ToolMessage) or not message.id or message.name not in FOLDABLE:
        return False
    if not isinstance(message.content, str) or message.status == "error":
        return False
    text = message.content.lstrip()
    if text.startswith(("Error", "Tool result unavailable:")):
        return False
    if message.name == "exec":
        return text.split("\n", 1)[0] == "Exit code: 0" and "\nError:" not in text
    if message.name in {"write_file", "edit_file"}:
        return text.startswith("Successfully ")
    return True


def _project(ai: AIMessage, replies: list[ToolMessage]):
    calls = []
    compact = []
    saved = 0
    for call, reply in zip(ai.tool_calls, replies, strict=True):
        args = dict(call["args"])
        if call["name"] in {"write_file", "edit_file"}:
            for key in ("content", "old_text", "new_text"):
                value = args.get(key)
                if isinstance(value, str) and len(value) > 1024:
                    args[key] = "[folded after success; use read_file if current contents are needed]"
                    saved += _size(value) - _size(args[key])
        calls.append({**call, "args": args})
        text = str(reply.content)
        if len(text) > 2048:
            preview = f"[Folded result: read_folded_result(result_id={reply.id}) for exact text]\n{text[:1024]}\n…\n{text[-256:]}"
            saved += _size(text) - _size(preview)
            reply = reply.model_copy(update={"content": preview})
        compact.append(reply)
    # Some providers duplicate raw arguments in additional_kwargs.
    extra = {k: v for k, v in ai.additional_kwargs.items() if k != "tool_calls"}
    return [ai.model_copy(update={"tool_calls": calls, "additional_kwargs": extra}), *compact], saved


def fold_history(messages: list[BaseMessage], previous: list[str], policy: ToolFoldingConfig):
    """Pin prior choices by receipt ID, never by provider call IDs (which may repeat)."""
    measured = _estimate(messages)
    before = measured if measured is not None else sum(
        _size(str(m.content)) + 8 + (_size(str(m.tool_calls)) if isinstance(m, AIMessage) else 0)
        for m in messages
    )
    metrics = {"estimated_input": before, "new_savings": 0, "new_batches": 0}
    if not policy.enabled or (not previous and before < policy.trigger_tokens):
        return messages, previous, metrics
    result = list(messages)
    pinned = set(previous)
    batches = [i for i, m in enumerate(messages) if isinstance(m, AIMessage) and m.tool_calls]
    pending = []
    savings = 0
    for ordinal, i in enumerate(batches):
        ai = messages[i]
        if not isinstance(ai, AIMessage) or ai.invalid_tool_calls:
            continue
        end = i + 1 + len(ai.tool_calls)
        replies = [r for r in messages[i + 1:end] if isinstance(r, ToolMessage)]
        if (len(replies) != len(ai.tool_calls) or (end < len(messages) and isinstance(messages[end], ToolMessage))
                or not all(_eligible(r) and r.tool_call_id == c["id"] and r.name == c["name"]
                           for r, c in zip(replies, ai.tool_calls, strict=True))):
            continue
        ids = [r.id for r in replies if r.id]
        if ids[0] in pinned:
            projected, gain = _project(ai, replies)
            result[i:end] = projected
            if measured is None:
                before -= gain
                metrics["estimated_input"] = before
            continue
        if (before < policy.trigger_tokens or ordinal >= len(batches) - policy.keep_batches
                or before - savings <= policy.target_tokens):
            continue
        projected, gain = _project(ai, replies)
        if gain > 0:
            pending.append((i, end, ids, projected))
            savings += gain
    if before < policy.trigger_tokens or savings < policy.min_savings:
        return result, previous, metrics
    updated = list(previous)
    for start, end, ids, projected in pending:
        result[start:end] = projected
        updated.extend(ids)
    metrics.update(new_savings=savings, new_batches=len(pending))
    return result, updated, metrics


class ReadFoldedInput(BaseModel):
    result_id: str = Field(min_length=1, max_length=256)
    offset: int = Field(default=0, ge=0)


class ReadFoldedResult(BaseTool):
    name: str = "read_folded_result"
    description: str = "Read a page of an earlier folded tool result by its result_id. Use next_offset for more."
    args_schema: ArgsSchema | None = ReadFoldedInput
    _inspect: Callable[[str], Awaitable[StateSnapshot]] = PrivateAttr()

    def __init__(self, inspect_state):
        super().__init__()
        self._inspect = inspect_state

    async def _arun(self, result_id: str, *, config: RunnableConfig, offset: int = 0):
        state = (await self._inspect(config.get("configurable", {})["thread_id"])).values
        if result_id in state.get("folded_results", []):
            for message in state["messages"]:
                if isinstance(message, ToolMessage) and message.id == result_id and _eligible(message):
                    text = str(message.content)
                    end = offset + 6000
                    return json.dumps({"text": text[offset:end], "next_offset": end if end < len(text) else None},
                                      ensure_ascii=False)
        return "Error: Unknown folded result in this session."

    def _run(self, **kwargs):
        raise NotImplementedError("Use ainvoke")
