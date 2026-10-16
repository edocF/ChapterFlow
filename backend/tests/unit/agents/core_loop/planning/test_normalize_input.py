import json
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from chapterflow.agents.core_loop.planning.nodes.normalize_input import normalize_input
from chapterflow.agents.core_loop.planning.state import PlanningState
from chapterflow.api.schemas.learning_tasks import StartLearningTaskRequest
from chapterflow.db.repositories.errors import IdempotencyConflictError, TaskNotFoundError
from tests.fakes.repositories import FakeLearningRepository


def initial_state() -> PlanningState:
    return {
        "task_id": str(uuid4()),
        "run_id": str(uuid4()),
        "latest_user_input": {
            "input_id": str(uuid4()),
            "topic": "  Python 异步编程  ",
            "learning_goal": " 理解事件循环 ",
            "learner_message": "  我会 Python 基础。 ",
        },
        "processed_input_keys": [],
    }


def interaction(event_id: str) -> dict:
    return {
        "event_id": event_id,
        "occurred_at": "2026-10-16T10:00:00Z",
        "type": "answer_submitted",
        "chapter_id": "chapter-01",
        "chapter_version": 1,
        "interaction_id": "question-01",
        "attempt": 1,
        "payload": {"answer": "B"},
    }


@pytest.mark.asyncio
async def test_creation_reuses_request_validation_and_preserves_source_identity() -> None:
    repository = FakeLearningRepository()
    state = initial_state()
    update = await normalize_input(state, repository)
    normalized = update["normalized_input"]
    assert update["is_duplicate"] is False
    assert normalized["kind"] == "task_intake"
    assert normalized["payload"]["topic"] == "Python 异步编程"
    assert normalized["payload"]["learner_message"] == "我会 Python 基础。"
    source_id = state["latest_user_input"]["input_id"]
    assert normalized["sources"] == [{"kind": "task_intake", "source_id": source_id}]
    assert normalized["input_keys"] == [f"task_intake:{source_id}"]
    assert (await repository.get_task(UUID(state["task_id"]))).topic == "Python 异步编程"
    assert state["latest_user_input"]["topic"] == "  Python 异步编程  "
    json.dumps(update)


@pytest.mark.asyncio
async def test_persisted_but_unprocessed_input_is_not_skipped_after_recovery() -> None:
    repository = FakeLearningRepository()
    state = initial_state()
    request = StartLearningTaskRequest.model_validate(state["latest_user_input"])
    original = await repository.create_task(UUID(state["task_id"]), request)
    state["task_id"] = str(uuid4())
    update = await normalize_input(state, repository)
    assert update["task_id"] == str(original.task_id)
    assert update["is_duplicate"] is False
    assert update["normalized_input"]["payload"]["input_id"] == str(request.input_id)


@pytest.mark.asyncio
async def test_processed_creation_replay_does_not_produce_another_candidate() -> None:
    repository = FakeLearningRepository()
    state = initial_state()
    first = await normalize_input(state, repository)
    state["processed_input_keys"] = first["normalized_input"]["input_keys"]
    repeated = await normalize_input(state, repository)
    assert repeated["is_duplicate"] is True
    assert repeated["normalized_input"] is None


@pytest.mark.asyncio
async def test_message_remains_natural_language_and_processed_replays_are_checked() -> None:
    repository = FakeLearningRepository()
    state = initial_state()
    await normalize_input(state, repository)
    state["latest_user_input"] = {
        "message_id": "msg-01",
        "reply_to_message_id": "assistant-01",
        "content": "  我不清楚事件循环怎么调度。 ",
    }
    first = await normalize_input(state, repository)
    normalized = first["normalized_input"]
    assert normalized["kind"] == "user_message"
    assert normalized["payload"]["content"] == "我不清楚事件循环怎么调度。"
    assert normalized["sources"] == [{"kind": "user_message", "source_id": "msg-01"}]
    state["processed_input_keys"] = normalized["input_keys"]
    assert (await normalize_input(state, repository))["is_duplicate"] is True
    state["latest_user_input"]["content"] = "相同 ID 的不同回答"
    with pytest.raises(IdempotencyConflictError):
        await normalize_input(state, repository)


@pytest.mark.asyncio
async def test_event_candidates_exclude_processed_ids_even_in_a_new_batch() -> None:
    repository = FakeLearningRepository()
    state = initial_state()
    await normalize_input(state, repository)
    state["latest_user_input"] = {"input_id": str(uuid4()), "events": [interaction("event-01")]}
    first = await normalize_input(state, repository)
    state["processed_input_keys"] = first["normalized_input"]["input_keys"]
    state["latest_user_input"] = {
        "input_id": str(uuid4()),
        "events": [interaction("event-01"), interaction("event-02")],
    }
    update = await normalize_input(state, repository)
    normalized = update["normalized_input"]
    assert update["is_duplicate"] is False
    assert normalized["payload"]["events"] == [interaction("event-02")]
    assert normalized["sources"] == [{"kind": "learning_event", "source_id": "event-02"}]
    assert normalized["input_keys"] == ["learning_event:event-02"]
    assert normalized["payload"]["events"][0]["payload"] == {"answer": "B"}


@pytest.mark.asyncio
async def test_event_batch_with_only_processed_events_has_no_candidates() -> None:
    repository = FakeLearningRepository()
    state = initial_state()
    await normalize_input(state, repository)
    state["latest_user_input"] = {"input_id": str(uuid4()), "events": [interaction("event-01")]}
    first = await normalize_input(state, repository)
    state["processed_input_keys"] = first["normalized_input"]["input_keys"]
    state["latest_user_input"]["input_id"] = str(uuid4())
    update = await normalize_input(state, repository)
    assert update["is_duplicate"] is True
    assert update["normalized_input"] is None


@pytest.mark.asyncio
async def test_identical_ids_inside_a_batch_are_deduplicated_before_persistence() -> None:
    repository = FakeLearningRepository()
    state = initial_state()
    await normalize_input(state, repository)
    state["latest_user_input"] = {
        "input_id": str(uuid4()),
        "events": [interaction("event-01"), interaction("event-01")],
    }
    update = await normalize_input(state, repository)
    assert update["normalized_input"]["payload"]["events"] == [interaction("event-01")]
    changed = interaction("event-01")
    changed["payload"] = {"answer": "C"}
    state["latest_user_input"] = {
        "input_id": str(uuid4()),
        "events": [interaction("event-01"), changed],
    }
    with pytest.raises(IdempotencyConflictError):
        await normalize_input(state, repository)


@pytest.mark.asyncio
async def test_normalization_does_not_mark_input_processed_or_write_learning_judgments() -> None:
    repository = FakeLearningRepository()
    state = initial_state()
    state["next_chapter_topic"] = "过时的 topic"
    state["planning_result"] = {"status": "ready"}
    update = await normalize_input(state, repository)
    assert "processed_input_keys" not in update
    assert state["processed_input_keys"] == []
    assert update["next_chapter_topic"] is None
    assert update["planning_result"] is None
    assert await repository.get_latest_learner_state(UUID(state["task_id"])) is None
    assert await repository.get_latest_roadmap(UUID(state["task_id"])) is None


@pytest.mark.asyncio
async def test_processed_keys_survive_subgraph_exit_and_checkpoint_reload() -> None:
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph

    from chapterflow.agents.core_loop.state import LearningLoopState

    repository = FakeLearningRepository()
    state = initial_state()

    async def normalize(current: PlanningState) -> dict:
        return await normalize_input(current, repository)

    def consume(current: PlanningState) -> dict:
        # Test-only consumer stands in for a successfully completed downstream node.
        candidate = current.get("normalized_input")
        if candidate is None:
            return {}
        return {
            "processed_input_keys": current.get("processed_input_keys", [])
            + candidate["input_keys"],
        }

    planning = StateGraph(PlanningState)
    planning.add_node("normalize", normalize)
    planning.add_node("consume", consume)
    planning.add_edge(START, "normalize")
    planning.add_edge("normalize", "consume")
    planning.add_edge("consume", END)
    parent = StateGraph(LearningLoopState)
    parent.add_node("planning", planning.compile())
    parent.add_edge(START, "planning")
    parent.add_edge("planning", END)
    saver = InMemorySaver()
    config = {"configurable": {"thread_id": state["task_id"]}}
    graph = parent.compile(checkpointer=saver)
    first = await graph.ainvoke(state, config)
    expected = [f"task_intake:{state['latest_user_input']['input_id']}"]
    assert first["processed_input_keys"] == expected
    assert "normalized_input" not in first
    rebuilt = parent.compile(checkpointer=saver)
    assert (await rebuilt.aget_state(config)).values["processed_input_keys"] == expected
    second = await rebuilt.ainvoke(
        {"task_id": state["task_id"], "latest_user_input": state["latest_user_input"]},
        config,
    )
    assert second["processed_input_keys"] == expected
    assert (await rebuilt.aget_state(config)).values["processed_input_keys"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"diagnostic_answer": "B"},
        {"message_id": "m", "content": " "},
        {
            "input_id": str(uuid4()),
            "events": [{**interaction("event-01"), "occurred_at": "2026-10-16T10:00:00"}],
        },
    ],
)
async def test_invalid_inputs_fail_before_persistence(payload: dict | None) -> None:
    repository = FakeLearningRepository()
    state = initial_state()
    state["latest_user_input"] = payload
    with pytest.raises((ValueError, ValidationError)):
        await normalize_input(state, repository)
    with pytest.raises(TaskNotFoundError):
        await repository.get_task(UUID(state["task_id"]))
