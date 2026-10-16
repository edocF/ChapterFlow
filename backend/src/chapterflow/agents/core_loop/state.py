from typing import Any, Required, TypedDict


class LearningLoopState(TypedDict, total=False):
    task_id: Required[str]
    run_id: str
    status: str
    latest_user_input: dict[str, Any] | None
    pending_questions: list[dict[str, Any]]
    learner_state_id: str | None
    roadmap_version_id: str | None
    next_chapter_topic: str | None
    current_chapter_id: str | None
    evidence_batch_id: str | None
    planning_result: dict[str, Any] | None
    error: dict[str, Any] | None
    # Consumers add keys only after successfully handling their corresponding inputs.
    processed_input_keys: list[str]
