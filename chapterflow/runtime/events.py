"""界面进度通道；不会进入模型上下文或 checkpoint。"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

EventKind = Literal[
    "turn_started",
    "model_started",
    "message",
    "sandbox_preparing",
    "tool_started",
    "tool_finished",
    "turn_finished",
]
TurnStatus = Literal["running", "completed", "cancelled", "failed"]


@dataclass(frozen=True)
class AgentEvent:
    turn_id: str
    session_key: str
    seq: int
    kind: EventKind
    text: str = ""
    tool_name: str = ""
    tool_call_id: str = ""
    status: TurnStatus | None = None


ProgressCallback = Callable[..., None]
