"""界面进度通道；不会进入模型上下文或 checkpoint。"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

EventKind = Literal[
    "turn_started",
    "model_started",
    "message",
    "sandbox_preparing",
    "tool_started",
    "tool_finished",
    "todo/write",
    "research_step",
    "turn_finished",
    "user_input_requested",
    "book_validating",
    "book_saving",
    "book_saved",
    "stage_started",
    "stage_finished",
    "review_round",
    "publication_halted",
    "publication_degraded",
]
TurnStatus = Literal["running", "completed", "cancelled", "failed", "waiting"]


@dataclass(frozen=True)
class AgentEvent:
    turn_id: str
    session_key: str
    seq: int
    kind: EventKind
    text: str = ""
    tool_name: str = ""
    tool_call_id: str = ""
    parent_call_id: str = ""
    stage: str = ""
    actor: str = ""
    status: TurnStatus | None = None
    question: dict | None = None
    detail: str = ""
    success: bool | None = None
    todos: list[dict[str, str]] | None = None
    occurred_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


ProgressCallback = Callable[..., None]
