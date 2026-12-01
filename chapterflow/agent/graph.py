"""父子 Agent 共用的图连线、工具执行与模型调用预算。"""

from collections.abc import Mapping
from typing import Annotated, Any, TypedDict, cast

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from loguru import logger


class AgentState(TypedDict):
    """图状态；是否持久化由编译时的 checkpointer 决定。"""

    messages: Annotated[list[BaseMessage], add_messages]
    iterations: int
    sandbox: dict[str, str] | None


def build_agent_graph(
    *,
    agent_node,
    tools_node,
    should_continue,
    finish_limit_node,
    prepare_sandbox_node=None,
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
    graph.add_conditional_edges(
        "agent",
        should_continue,
        {
            "tools": tools_entry,
            "finish_limit": "finish_limit",
            END: END,
        },
    )
    graph.add_edge("tools", "agent")
    graph.add_edge("finish_limit", END)
    return graph.compile(checkpointer=checkpointer)


def route_after_model(state: AgentState, max_iterations: int) -> str:
    last = state["messages"][-1]
    if not isinstance(last, AIMessage) or not last.tool_calls:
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
    receipts = [
        cancel_tool_call(call) for call in cast(AIMessage, state["messages"][-1]).tool_calls
    ]
    return {"messages": [*receipts, AIMessage(content=final_response)]}


async def execute_tool_calls(tool_calls, tools, config, *, on_progress=None) -> list[ToolMessage]:
    receipts = []
    for call in tool_calls:
        name = call["name"]
        logger.debug(f"Executing tool {name}")
        if on_progress is not None:
            on_progress("tool_started", tool_name=name, tool_call_id=call["id"])
        result = await tools.execute(name, call["args"], config=config)
        if on_progress is not None:
            on_progress("tool_finished", tool_name=name, tool_call_id=call["id"])
        receipts.append(ToolMessage(content=result, tool_call_id=call["id"], name=name))
    return receipts
