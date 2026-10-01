from uuid import uuid4

import pytest

from chapterflow.contracts.learning_event import (
    InteractionLearningEvent,
    LearningEventBatchInput,
)
from chapterflow.contracts.transport import UserMessageInput
from chapterflow.learning_model.models import (
    CompetencyState,
    Evidence,
    EvidenceKind,
    EvidenceSource,
    EvidenceSourceKind,
    LearnerState,
    MasteryStatus,
    Roadmap,
    RoadmapNode,
)
from chapterflow.learning_model.repositories import (
    ActiveRunConflictError,
    CreateLearningTask,
    IdempotencyConflictError,
    ProductRepository,
    TaskStatus,
    UnknownEvidenceError,
    UnknownEvidenceSourceError,
    VersionConflictError,
)
from tests.fakes.repositories import FakeProductRepository


@pytest.fixture
def repository() -> ProductRepository:
    return FakeProductRepository()


@pytest.mark.asyncio
async def test_create_task_is_idempotent_and_rejects_reused_input_with_new_content(
    repository: ProductRepository,
) -> None:
    command = create_task_command()

    first = await repository.create_task(command)
    replay = await repository.create_task(command)

    assert first.created is True
    assert replay.created is False
    assert replay.task == first.task

    conflicting = command.model_copy(update={"learning_goal": "一个不同的目标"})
    with pytest.raises(IdempotencyConflictError):
        await repository.create_task(conflicting)


@pytest.mark.asyncio
async def test_messages_and_learning_events_are_saved_once(
    repository: ProductRepository,
) -> None:
    command = create_task_command()
    await repository.create_task(command)
    message = UserMessageInput(message_id="msg-01", content="我还不能解释事件循环。")
    event_batch = learning_event_batch()

    assert await repository.append_user_message(command.task_id, message) is True
    assert await repository.append_user_message(command.task_id, message) is False
    assert await repository.append_learning_events(command.task_id, event_batch) == 1
    assert await repository.append_learning_events(command.task_id, event_batch) == 0

    changed_message = message.model_copy(update={"content": "同一个 ID 的不同内容"})
    with pytest.raises(IdempotencyConflictError):
        await repository.append_user_message(command.task_id, changed_message)


@pytest.mark.asyncio
async def test_learner_state_requires_existing_evidence_sources_and_next_version(
    repository: ProductRepository,
) -> None:
    command = create_task_command()
    await repository.create_task(command)
    state = learner_state(version=1)
    unknown_evidence = evidence_from(EvidenceSourceKind.USER_MESSAGE, "missing-message")

    with pytest.raises(UnknownEvidenceSourceError):
        await repository.append_learner_state(command.task_id, state, (unknown_evidence,))

    message = UserMessageInput(message_id="msg-01", content="我还不能解释事件循环。")
    await repository.append_user_message(command.task_id, message)
    stored = await repository.append_learner_state(
        command.task_id,
        state,
        (evidence_from(EvidenceSourceKind.USER_MESSAGE, "msg-01"),),
    )

    assert stored.state.version == 1
    assert len(stored.evidence) == 1

    with pytest.raises(VersionConflictError):
        await repository.append_learner_state(command.task_id, state, ())


@pytest.mark.asyncio
async def test_learner_state_cannot_reference_an_unknown_evidence_id(
    repository: ProductRepository,
) -> None:
    command = create_task_command()
    await repository.create_task(command)
    message = UserMessageInput(message_id="msg-01", content="事件循环还不熟悉。")
    await repository.append_user_message(command.task_id, message)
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
            command.task_id,
            invalid_state,
            (evidence_from(EvidenceSourceKind.USER_MESSAGE, message.message_id),),
        )


@pytest.mark.asyncio
async def test_roadmap_versions_are_append_only_and_remain_addressable(
    repository: ProductRepository,
) -> None:
    command = create_task_command()
    await repository.create_task(command)

    first = await repository.append_roadmap_version(command.task_id, roadmap(version=1))
    second = await repository.append_roadmap_version(command.task_id, roadmap(version=2))

    assert first.roadmap.version == 1
    assert second.roadmap.version == 2
    assert (await repository.get_roadmap_version(command.task_id, 1)).record_id == first.record_id
    assert (await repository.get_task_context(command.task_id)).latest_roadmap == second

    with pytest.raises(VersionConflictError):
        await repository.append_roadmap_version(command.task_id, roadmap(version=2))


@pytest.mark.asyncio
async def test_run_claim_uses_optimistic_task_version_and_single_active_run(
    repository: ProductRepository,
) -> None:
    command = create_task_command()
    created = await repository.create_task(command)
    run_id = uuid4()

    claimed = await repository.claim_run(command.task_id, run_id, created.task.version)
    assert claimed.active_run_id == run_id
    assert claimed.status is TaskStatus.RUNNING

    with pytest.raises(VersionConflictError):
        await repository.claim_run(command.task_id, uuid4(), created.task.version)
    with pytest.raises(ActiveRunConflictError):
        await repository.claim_run(command.task_id, uuid4(), claimed.version)

    finished = await repository.finish_run(command.task_id, run_id, TaskStatus.PLANNING_READY)
    assert finished.active_run_id is None
    assert finished.status is TaskStatus.PLANNING_READY


def create_task_command() -> CreateLearningTask:
    return CreateLearningTask(
        task_id=uuid4(),
        input_id=uuid4(),
        topic="Python 异步编程",
        learning_goal="独立编写一个可靠的异步爬虫",
        learner_message="我会 Python 基础，但没有系统学过异步。",
    )


def learning_event_batch() -> LearningEventBatchInput:
    return LearningEventBatchInput(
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
