from datetime import UTC
from typing import Any
from uuid import UUID

from chapterflow.agents.core_loop.planning.state import (
    NormalizedInput,
    NormalizedInputKind,
    PlanningState,
)
from chapterflow.api.schemas.learning_events import LearningEvent, LearningEventBatchRequest
from chapterflow.api.schemas.learning_tasks import StartLearningTaskRequest
from chapterflow.api.schemas.messages import UserMessageRequest
from chapterflow.db.repositories.errors import IdempotencyConflictError
from chapterflow.db.repositories.learning import LearningRepository


async def normalize_input(
    state: PlanningState,
    repository: LearningRepository,
) -> dict[str, Any]:
    """Persist validated facts and expose unprocessed inputs without judging learning."""
    raw = state.get("latest_user_input")
    if not raw:
        raise ValueError("latest_user_input must contain a creation request, message or events")

    task_id = UUID(state["task_id"])
    processed = set(state.get("processed_input_keys", []))
    kind: NormalizedInputKind
    sources: list[dict[str, str]]

    if "events" in raw:
        batch = LearningEventBatchRequest.model_validate(raw)
        unique_events: dict[str, LearningEvent] = {}
        for event in batch.events:
            if event.occurred_at.utcoffset() is None:
                raise ValueError("event occurred_at must include a timezone")
            event = event.model_copy(update={"occurred_at": event.occurred_at.astimezone(UTC)})
            existing = unique_events.get(event.event_id)
            if existing is not None and existing != event:
                raise IdempotencyConflictError("event_id was reused with different event content")
            unique_events[event.event_id] = event
        batch = batch.model_copy(update={"events": list(unique_events.values())})
        await repository.append_learning_events(task_id, batch)
        remaining = [
            event for event in batch.events if f"learning_event:{event.event_id}" not in processed
        ]
        kind = "learning_events"
        payload = batch.model_dump(mode="json")
        payload["events"] = [event.model_dump(mode="json") for event in remaining]
        sources = [{"kind": "learning_event", "source_id": event.event_id} for event in remaining]
    elif "message_id" in raw:
        message = UserMessageRequest.model_validate(raw)
        await repository.append_user_message(task_id, message)
        kind = "user_message"
        payload = message.model_dump(mode="json")
        sources = [{"kind": "user_message", "source_id": message.message_id}]
    elif "input_id" in raw:
        request = StartLearningTaskRequest.model_validate(raw)
        task = await repository.create_task(task_id, request)
        task_id = task.task_id
        kind = "task_intake"
        payload = request.model_dump(mode="json")
        sources = [{"kind": "task_intake", "source_id": str(request.input_id)}]
    else:
        raise ValueError("Unsupported learning input")

    input_keys = [f"{source['kind']}:{source['source_id']}" for source in sources]
    if not input_keys or all(key in processed for key in input_keys):
        return {"task_id": str(task_id), "is_duplicate": True, "normalized_input": None}

    normalized: NormalizedInput = {
        "kind": kind,
        "payload": payload,
        "sources": sources,
        "input_keys": input_keys,
    }
    return {
        "task_id": str(task_id),
        "is_duplicate": False,
        "normalized_input": normalized,
        "planning_result": None,
        "next_chapter_topic": None,
        "error": None,
    }
