"""Agent 图状态与单次执行运行时上下文定义。"""

from dataclasses import dataclass
from typing import Annotated, Any, NotRequired

from langchain.agents import AgentState

from chapterflow.runtime.events import ProgressCallback

MODEL_ENTRY_NODE = "ModelCallLimitMiddleware.before_model"


def _replace_value(_old: Any, new: Any) -> Any:
    """并发工具节点里允许多个工具调用幂等地写入同一最新值。"""
    return new


class ChapterFlowAgentState(AgentState[Any]):
    """主 Agent 持久化图状态；todos 与模型调用计数由内置中间件自动合并扩展。"""

    sandbox: NotRequired[Annotated[dict[str, Any] | None, _replace_value]]
    folded_results: NotRequired[list[str]]
    required_output: NotRequired[str | None]
    completion_base_revision: NotRequired[int | None]
    completion_status: NotRequired[str | None]
    completion_result: NotRequired[dict[str, Any] | None]


@dataclass(frozen=True)
class RunContext:
    """单次图执行的临时依赖（通过 LangGraph Runtime.context 传入，不写入 checkpoint）。"""

    on_progress: ProgressCallback | None = None
    subagents: Any = None
    session_key: str = ""
    user_input_enabled: bool = False
