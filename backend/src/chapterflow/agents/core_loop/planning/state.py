from typing import Any, Literal, TypedDict

from chapterflow.agents.core_loop.state import LearningLoopState

NormalizedInputKind = Literal["task_intake", "user_message", "learning_events"]


class NormalizedInput(TypedDict):
    kind: NormalizedInputKind
    payload: dict[str, Any]
    sources: list[dict[str, str]]
    input_keys: list[str]


class PlanningState(LearningLoopState, total=False):
    normalized_input: NormalizedInput | None
    is_duplicate: bool
    diagnostic_messages: list[dict[str, Any]]
