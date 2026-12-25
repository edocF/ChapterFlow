"""无效工具调用修复、取消回执与历史消息规范化辅助。"""

import hashlib
from collections.abc import Mapping
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage


def cancel_tool_call(tool_call: Mapping[str, Any]) -> ToolMessage:
    return ToolMessage(
        content="Tool not executed: this turn reached its model-call limit.",
        tool_call_id=tool_call["id"],
        name=tool_call["name"],
    )


def normalize_invalid_tool_calls(message: AIMessage) -> AIMessage:
    """Assign stable wire identities to unexecutable calls; never invent executable arguments."""
    if all(call.get("id") and call.get("name") for call in message.invalid_tool_calls):
        return message
    calls = []
    for index, call in enumerate(message.invalid_tool_calls):
        digest = hashlib.sha256(
            f"{message.id}:{index}:{call.get('name')}:{call.get('args')}".encode()
        ).hexdigest()[:24]
        calls.append(
            {
                **call,
                "id": call.get("id") or f"invalid_{digest}",
                "name": call.get("name") or "invalid_tool",
            }
        )
    return message.model_copy(update={"invalid_tool_calls": calls})


def invalid_tool_receipts(message: AIMessage) -> list[ToolMessage]:
    """Malformed arguments still have call IDs on the wire and require explicit replies."""
    receipts = []
    for call in normalize_invalid_tool_calls(message).invalid_tool_calls:
        receipts.append(
            ToolMessage(
                content=(
                    "Error: Invalid JSON tool arguments. This call was NOT executed. "
                    "Regenerate COMPLETE JSON arguments. If output was truncated, keep "
                    "reasoning brief and split large writes into smaller components."
                ),
                tool_call_id=call["id"],
                name=call.get("name") or "invalid_tool",
                additional_kwargs={"chapterflow_invalid_tool_call": True},
            )
        )
    return receipts


def repair_invalid_tool_history(history: list[BaseMessage]) -> list[BaseMessage]:
    """Pair legacy invalid calls in model input without rewriting saved user history."""
    result: list[BaseMessage] = []
    pending: dict[str, ToolMessage] = {}
    for message in history:
        if isinstance(message, AIMessage):
            message = normalize_invalid_tool_calls(message)
        if not isinstance(message, ToolMessage):
            result.extend(pending.values())
            pending = {}
        else:
            pending.pop(message.tool_call_id, None)
        result.append(message)
        if isinstance(message, AIMessage):
            pending = {receipt.tool_call_id: receipt for receipt in invalid_tool_receipts(message)}
    result.extend(pending.values())
    return result
