from uuid import uuid4

import pytest

from chapterflow.api.schemas.learning_events import (
    InteractionLearningEvent,
    LearningEventBatchRequest,
)
from chapterflow.api.schemas.learning_tasks import StartLearningTaskRequest
from chapterflow.api.schemas.messages import UserMessageRequest
from chapterflow.db.models import EvidenceBatch, LearnerStateSnapshot, LearningTask, RoadmapVersion
from chapterflow.db.repositories.errors import (
    ActiveRunConflictError,
    IdempotencyConflictError,
    UnknownEvidenceError,
    UnknownEvidenceSourceError,
    VersionConflictError,
)
from chapterflow.domain.enums import MasteryStatus, TaskStatus
from chapterflow.domain.evidence import Evidence, EvidenceKind, EvidenceSource, EvidenceSourceKind
from chapterflow.domain.learner_states import CompetencyState, LearnerState
from chapterflow.domain.roadmaps import Roadmap, RoadmapNode
from tests.fakes.repositories import FakeLearningRepository


@pytest.fixture
def repository() -> FakeLearningRepository:
    return FakeLearningRepository()


@pytest.mark.asyncio
async def test_create_task_is_idempotent_and_rejects_reused_input_with_new_content(
    repository: FakeLearningRepository,
) -> None:
    command = create_task_request()
    task_id = uuid4()

    first = await repository.create_task(task_id, command)
    replay = await repository.create_task(uuid4(), command)

    assert isinstance(first, LearningTask)
    assert replay.task_id == first.task_id == task_id

    conflicting = command.model_copy(update={"learning_goal": "一个不同的目标"})
    with pytest.raises(IdempotencyConflictError):
        await repository.create_task(uuid4(), conflicting)


@pytest.mark.asyncio
async def test_messages_and_learning_events_are_saved_once(
    repository: FakeLearningRepository,
) -> None:
    command = create_task_request()
    task_id = uuid4()
    await repository.create_task(task_id, command)
    message = UserMessageRequest(message_id="msg-01", content="我还不能解释事件循环。")
    event_batch = learning_event_batch()

    assert await repository.append_user_message(task_id, message) is True
    assert await repository.append_user_message(task_id, message) is False
    assert await repository.append_learning_events(task_id, event_batch) == 1
    assert await repository.append_learning_events(task_id, event_batch) == 0

    changed_message = message.model_copy(update={"content": "同一个 ID 的不同内容"})
    with pytest.raises(IdempotencyConflictError):
        await repository.append_user_message(task_id, changed_message)


@pytest.mark.asyncio
async def test_learner_state_requires_existing_evidence_sources_and_next_version(
    repository: FakeLearningRepository,
) -> None:
    command = create_task_request()
    task_id = uuid4()
    await repository.create_task(task_id, command)
    state = learner_state(version=1)
    unknown_evidence = evidence_from(EvidenceSourceKind.USER_MESSAGE, "missing-message")

    with pytest.raises(UnknownEvidenceSourceError):
        await repository.append_learner_state(task_id, state, (unknown_evidence,))

    message = UserMessageRequest(message_id="msg-01", content="我还不能解释事件循环。")
    await repository.append_user_message(task_id, message)
    stored = await repository.append_learner_state(
        task_id,
        state,
        (evidence_from(EvidenceSourceKind.USER_MESSAGE, "msg-01"),),
    )

    assert isinstance(stored, LearnerStateSnapshot)
    assert stored.version == 1
    batch = await repository.get_evidence_batch(stored.record_id)
    assert isinstance(batch, EvidenceBatch)
    assert len(batch.evidence) == 1

    with pytest.raises(VersionConflictError):
        await repository.append_learner_state(task_id, state, ())


@pytest.mark.asyncio
async def test_learner_state_cannot_reference_an_unknown_evidence_id(
    repository: FakeLearningRepository,
) -> None:
    command = create_task_request()
    task_id = uuid4()
    await repository.create_task(task_id, command)
    message = UserMessageRequest(message_id="msg-01", content="事件循环还不熟悉。")
    await repository.append_user_message(task_id, message)
    invalid_state = learner_state(version=1).model_copy(
        update={
            "competencies": (
                CompetencyState(
                    competency_id="event-loop",
                    name="解释事件循环",
                    mastery_status=MasteryStatus.DEVELOPING,
                    confidence=0.6,
                    evidence_ids=("evidence-that-does-not-exist",),
                ),
            )
        }
    )

    with pytest.raises(UnknownEvidenceError):
        await repository.append_learner_state(
            task_id,
            invalid_state,
            (evidence_from(EvidenceSourceKind.USER_MESSAGE, message.message_id),),
        )


@pytest.mark.asyncio
async def test_roadmap_versions_are_append_only_and_remain_addressable(
    repository: FakeLearningRepository,
) -> None:
    command = create_task_request()
    task_id = uuid4()
    await repository.create_task(task_id, command)

    first = await repository.append_roadmap_version(task_id, roadmap(version=1))
    second = await repository.append_roadmap_version(task_id, roadmap(version=2))

    assert isinstance(first, RoadmapVersion)
    assert isinstance(second, RoadmapVersion)
    assert first.version == 1
    assert second.version == 2
    assert (await repository.get_roadmap_version(task_id, 1)).record_id == first.record_id
    assert (await repository.get_latest_roadmap(task_id)).record_id == second.record_id

    with pytest.raises(VersionConflictError):
        await repository.append_roadmap_version(task_id, roadmap(version=2))


@pytest.mark.asyncio
async def test_run_claim_uses_optimistic_task_version_and_single_active_run(
    repository: FakeLearningRepository,
) -> None:
    command = create_task_request()
    task_id = uuid4()
    created = await repository.create_task(task_id, command)
    run_id = uuid4()

    claimed = await repository.claim_run(task_id, run_id, created.version)
    assert claimed.active_run_id == run_id
    assert claimed.status == TaskStatus.RUNNING

    with pytest.raises(VersionConflictError):
        await repository.claim_run(task_id, uuid4(), created.version)
    with pytest.raises(ActiveRunConflictError):
        await repository.claim_run(task_id, uuid4(), claimed.version)

    finished = await repository.finish_run(task_id, run_id, TaskStatus.PLANNING_READY)
    assert finished.active_run_id is None
    assert finished.status == TaskStatus.PLANNING_READY


@pytest.mark.asyncio
async def test_empty_queries_and_latest_snapshot_lookup(
    repository: FakeLearningRepository,
) -> None:
    task_id = uuid4()
    await repository.create_task(task_id, create_task_request())
    assert isinstance(await repository.get_task(task_id), LearningTask)
    assert await repository.get_latest_learner_state(task_id) is None
    assert await repository.get_latest_roadmap(task_id) is None
    assert await repository.get_evidence_batch(uuid4()) is None

    state = learner_state(1).model_copy(update={"competencies": ()})
    first = await repository.append_learner_state(task_id, state, ())
    second = await repository.append_learner_state(
        task_id, state.model_copy(update={"version": 2}), ()
    )
    latest = await repository.get_latest_learner_state(task_id)
    assert latest is not None
    assert latest.record_id == second.record_id
    batch = await repository.get_evidence_batch(first.record_id)
    assert isinstance(batch, EvidenceBatch)
    assert batch.evidence == []


@pytest.mark.asyncio
async def test_failed_event_batch_does_not_save_partial_events(
    repository: FakeLearningRepository,
) -> None:
    task_id = uuid4()
    await repository.create_task(task_id, create_task_request())
    original = learning_event_batch()
    await repository.append_learning_events(task_id, original)
    new_event = original.events[0].model_copy(update={"event_id": "new-event"})
    conflicting = original.events[0].model_copy(update={"payload": {"answer": "C"}})
    batch = LearningEventBatchRequest(input_id=uuid4(), events=[new_event, conflicting])
    with pytest.raises(IdempotencyConflictError):
        await repository.append_learning_events(task_id, batch)
    corrected = batch.model_copy(update={"events": [new_event, original.events[0]]})
    assert await repository.append_learning_events(task_id, corrected) == 1


def create_task_request() -> StartLearningTaskRequest:
    return StartLearningTaskRequest(
        input_id=uuid4(),
        topic="Python 异步编程",
        learning_goal="独立编写一个可靠的异步爬虫",
        learner_message="我会 Python 基础，但没有系统学过异步。",
    )


def learning_event_batch() -> LearningEventBatchRequest:
    return LearningEventBatchRequest(
        input_id=uuid4(),
        events=(
            InteractionLearningEvent(
                event_id="event-01",
                occurred_at="2026-10-01T10:00:00Z",
                type="answer_submitted",
                chapter_id="chapter-01",
                chapter_version=1,
                interaction_id="question-01",
                attempt=1,
                payload={"answer": "B"},
            ),
        ),
    )


def evidence_from(kind: EvidenceSourceKind, source_id: str) -> Evidence:
    return Evidence(
        evidence_id=f"evidence-{source_id}",
        kind=EvidenceKind.CONVERSATION_RESPONSE,
        summary="用户还不能解释事件循环。",
        sources=(EvidenceSource(kind=kind, source_id=source_id),),
        confidence=0.8,
    )


def learner_state(version: int) -> LearnerState:
    return LearnerState(
        version=version,
        summary_markdown="用户理解协程，但还不能解释事件循环。",
        competencies=(
            CompetencyState(
                competency_id="event-loop",
                name="解释事件循环",
                mastery_status=MasteryStatus.DEVELOPING,
                confidence=0.6,
                evidence_ids=("evidence-msg-01",),
            ),
        ),
    )


def roadmap(version: int) -> Roadmap:
    return Roadmap(
        version=version,
        learning_goal="独立编写一个可靠的异步爬虫",
        nodes=(
            RoadmapNode(
                node_id="event-loop-node",
                topic="事件循环如何调度协程",
                expected_capability="能够解释一次协程调度过程",
                target_competency_ids=("event-loop",),
            ),
        ),
    )
