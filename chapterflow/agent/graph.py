"""父子 Agent 共用的图连线、工具执行与模型调用预算。"""

import hashlib
from collections.abc import Hashable, Mapping
from typing import Annotated, Any, NotRequired, TypedDict, cast

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from loguru import logger

from chapterflow.agent.tools.todos import execute_todo


class AgentState(TypedDict):
    """图状态；是否持久化由编译时的 checkpointer 决定。"""

    messages: Annotated[list[BaseMessage], add_messages]
    iterations: int
    folded_results: NotRequired[list[str]]
    sandbox: dict[str, str] | None
    required_output: NotRequired[str | None]
    completion_base_revision: NotRequired[int | None]
    completion_status: NotRequired[str | None]
    completion_result: NotRequired[dict | None]


def build_agent_graph(
    *,
    agent_node,
    tools_node,
    should_continue,
    finish_limit_node,
    prepare_sandbox_node=None,
    completion_node=None,
    ask_user_node=None,
    context_schema=None,
    checkpointer=None,
):
    graph = StateGraph(AgentState, context_schema=context_schema)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", tools_node)
    graph.add_node("finish_limit", finish_limit_node)
    tools_entry = "tools"
    if prepare_sandbox_node is not None:
        graph.add_node("prepare_sandbox", prepare_sandbox_node)
        graph.add_edge("prepare_sandbox", "tools")
        tools_entry = "prepare_sandbox"
    graph.add_edge(START, "agent")
    routes: dict[Hashable, str] = {"tools": tools_entry, "finish_limit": "finish_limit", END: END}
    if ask_user_node is not None:
        graph.add_node("ask_user", ask_user_node)
        graph.add_edge("ask_user", "agent")
        routes["ask_user"] = "ask_user"
    if completion_node is not None:
        graph.add_node("complete", completion_node)
        routes["complete"] = "complete"
        graph.add_conditional_edges("complete", lambda state: "agent" if state.get("completion_status") == "repair" else END,
                                    {"agent": "agent", END: END})
    graph.add_conditional_edges(
        "agent",
        should_continue,
        routes,
    )
    graph.add_edge("tools", "agent")
    graph.add_edge("finish_limit", END)
    return graph.compile(checkpointer=checkpointer)


def route_after_model(state: AgentState, max_iterations: int) -> str:
    last = state["messages"][-1]
    if not isinstance(last, AIMessage) or not (last.tool_calls or last.invalid_tool_calls):
        return END
    if state["iterations"] >= max_iterations:
        logger.warning(f"Reached max_iterations={max_iterations}, stopping")
        return "finish_limit"
    return "tools"


def cancel_tool_call(tool_call: Mapping[str, Any]) -> ToolMessage:
    return ToolMessage(
        content="Tool not executed: this turn reached its model-call limit.",
        tool_call_id=tool_call["id"],
        name=tool_call["name"],
    )


def finish_model_limit(state: AgentState, final_response: str) -> dict[str, Any]:
    original = cast(AIMessage, state["messages"][-1])
    last = normalize_invalid_tool_calls(original)
    prefix = [last] if last is not original else []
    receipts = [
        cancel_tool_call(call) for call in last.tool_calls
    ]
    invalid_receipts = invalid_tool_receipts(last)
    if invalid_receipts:
        final_response = "模型返回的工具参数不完整，已达到本次模型调用上限；这些无效调用没有执行。请继续时拆分写入内容。"
    return {"messages": [*prefix, *receipts, *invalid_receipts, AIMessage(content=final_response)]}


def normalize_invalid_tool_calls(message: AIMessage) -> AIMessage:
    """Assign stable wire identities to unexecutable calls; never invent executable arguments."""
    if all(call.get("id") and call.get("name") for call in message.invalid_tool_calls):
        return message
    calls = []
    for index, call in enumerate(message.invalid_tool_calls):
        digest = hashlib.sha256(f"{message.id}:{index}:{call.get('name')}:{call.get('args')}".encode()).hexdigest()[:24]
        calls.append({**call, "id": call.get("id") or f"invalid_{digest}", "name": call.get("name") or "invalid_tool"})
    return message.model_copy(update={"invalid_tool_calls": calls})


def invalid_tool_receipts(message: AIMessage) -> list[ToolMessage]:
    """Malformed arguments still have call IDs on the wire and require explicit replies."""
    receipts = []
    for call in normalize_invalid_tool_calls(message).invalid_tool_calls:
        receipts.append(ToolMessage(
            content="Error: Invalid JSON tool arguments. This call was NOT executed. Regenerate COMPLETE JSON arguments. If output was truncated, keep reasoning brief and split large writes into smaller components.",
            tool_call_id=call["id"], name=call.get("name") or "invalid_tool",
            additional_kwargs={"chapterflow_invalid_tool_call": True},
        ))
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


async def execute_tool_calls(tool_calls, tools, config, *, on_progress=None) -> list[ToolMessage]:
    receipts = []
    for call in tool_calls:
        name = call["name"]
        logger.debug(f"Executing tool {name}")
        # File paths and safe summaries explain what is being worked on; never stream raw commands or source content.
        args = call["args"] if isinstance(call.get("args"), Mapping) else {}
        if name in {"read_file", "write_file", "edit_file", "list_dir"}:
            raw_detail = args.get("path", "")
            detail = raw_detail[:500] if isinstance(raw_detail, str) else ""
        elif name == "deep_search":
            raw_topic = args.get("topic", "")
            detail = raw_topic.splitlines()[0][:160] if isinstance(raw_topic, str) and raw_topic.strip() else ""
        elif name == "publish_book":
            raw_summary = args.get("summary", "")
            detail = raw_summary[:160] if isinstance(raw_summary, str) else ""
        else:
            detail = ""
        if on_progress is not None:
            on_progress("tool_started", tool_name=name, tool_call_id=call["id"], detail=detail)
        call_config = config
        if name == "deep_search":
            # Only nested research uses the parent ID to group its progress events.
            call_config = {
                **(config or {}),
                "configurable": {**((config or {}).get("configurable") or {}), "tool_call_id": call["id"]},
            }
        if name == "todo_write" and (tool := tools.get(name)) is not None:
            receipt = await execute_todo(tool, call, call_config, on_progress)
            result = str(receipt.content)
        else:
            result = await tools.execute(name, call["args"], config=call_config)
            receipt = ToolMessage(content=result, tool_call_id=call["id"], name=name)
        if on_progress is not None:
            success = not result.lstrip().startswith("Error")
            on_progress("tool_finished", tool_name=name, tool_call_id=call["id"], detail=detail,
                        success=success, text="" if success else "工具返回错误，等待 Agent 处理。")
        receipts.append(receipt)
    return receipts
