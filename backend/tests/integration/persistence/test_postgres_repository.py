import asyncio
import os
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config

from chapterflow.agents.core_loop.planning.nodes.normalize_input import normalize_input
from chapterflow.agents.core_loop.planning.state import PlanningState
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
    TaskNotFoundError,
    UnknownEvidenceError,
    UnknownEvidenceSourceError,
    VersionConflictError,
)
from chapterflow.db.repositories.learning import LearningRepository
from chapterflow.db.session import create_postgres_engine, create_session_factory
from chapterflow.domain.enums import MasteryStatus, TaskStatus
from chapterflow.domain.evidence import Evidence, EvidenceKind, EvidenceSource, EvidenceSourceKind
from chapterflow.domain.learner_states import CompetencyState, LearnerState
from chapterflow.domain.roadmaps import Roadmap, RoadmapNode

TEST_DATABASE_URL = os.getenv(
    "CHAPTERFLOW_TEST_DATABASE_URL",
    "postgresql+psycopg://postgres:123456@localhost:5432/mydb",
)
BACKEND_DIR = Path(__file__).parents[3]


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(config, "head")


@pytest_asyncio.fixture
async def repository() -> AsyncIterator[LearningRepository]:
    engine = create_postgres_engine(TEST_DATABASE_URL)
    yield LearningRepository(create_session_factory(engine))
    await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_keeps_task_inputs_messages_and_events_idempotent(
    repository: LearningRepository,
) -> None:
    create = create_task_request()
    task_id = uuid4()
    first = await repository.create_task(task_id, create)
    replay = await repository.create_task(uuid4(), create)
    message = UserMessageRequest(message_id=f"msg-{uuid4()}", content="我还不能解释事件循环。")
    batch = learning_event_batch()

    assert isinstance(first, LearningTask)
    assert replay.task_id == first.task_id == task_id
    assert await repository.append_user_message(task_id, message) is True
    assert await repository.append_user_message(task_id, message) is False
    assert await repository.append_learning_events(task_id, batch) == 1
    assert await repository.append_learning_events(task_id, batch) == 0

    with pytest.raises(IdempotencyConflictError):
        await repository.create_task(
            uuid4(), create.model_copy(update={"learning_goal": "复用 input_id 的不同目标"})
        )


@pytest.mark.asyncio
async def test_postgres_persists_traceable_evidence_and_versioned_snapshots(
    repository: LearningRepository,
) -> None:
    create = create_task_request()
    task_id = uuid4()
    await repository.create_task(task_id, create)
    message = UserMessageRequest(message_id=f"msg-{uuid4()}", content="事件循环还不熟悉。")

    with pytest.raises(UnknownEvidenceSourceError):
        await repository.append_learner_state(
            task_id,
            learner_state(1),
            (evidence_from("missing-message"),),
        )

    await repository.append_user_message(task_id, message)
    evidence = evidence_from(message.message_id)
    state = await repository.append_learner_state(
        task_id,
        learner_state(1, evidence_ids=(evidence.evidence_id,)),
        (evidence,),
    )
    roadmap_v1 = await repository.append_roadmap_version(task_id, roadmap(1))
    roadmap_v2 = await repository.append_roadmap_version(task_id, roadmap(2))
    batch = await repository.get_evidence_batch(state.record_id)
    latest_state = await repository.get_latest_learner_state(task_id)
    latest_roadmap = await repository.get_latest_roadmap(task_id)

    assert isinstance(state, LearnerStateSnapshot)
    assert isinstance(batch, EvidenceBatch)
    assert batch.evidence[0]["sources"][0]["source_id"] == message.message_id
    assert latest_state.record_id == state.record_id
    assert isinstance(latest_roadmap, RoadmapVersion)
    assert latest_roadmap.record_id == roadmap_v2.record_id
    assert (await repository.get_roadmap_version(task_id, 1)).record_id == roadmap_v1.record_id

    with pytest.raises(VersionConflictError):
        await repository.append_roadmap_version(task_id, roadmap(2))


@pytest.mark.asyncio
async def test_postgres_run_claim_and_finish_use_short_transactions(
    repository: LearningRepository,
) -> None:
    create = create_task_request()
    task_id = uuid4()
    created = await repository.create_task(task_id, create)
    run_id = uuid4()

    claimed = await repository.claim_run(task_id, run_id, created.version)
    assert isinstance(claimed, LearningTask)
    with pytest.raises(VersionConflictError):
        await repository.claim_run(task_id, uuid4(), created.version)
    with pytest.raises(ActiveRunConflictError):
        await repository.claim_run(task_id, uuid4(), claimed.version)
    with pytest.raises(ActiveRunConflictError):
        await repository.finish_run(task_id, uuid4(), TaskStatus.PLANNING_READY)

    finished = await repository.finish_run(
        task_id,
        run_id,
        TaskStatus.PLANNING_READY,
    )

    assert claimed.version == 2
    assert finished.version == 3
    assert finished.active_run_id is None
    assert finished.status == TaskStatus.PLANNING_READY
    assert claimed.active_run_id == run_id
    assert (await repository.get_task(task_id)).version == finished.version


@pytest.mark.asyncio
async def test_postgres_concurrent_task_replay_is_idempotent(
    repository: LearningRepository,
) -> None:
    create = create_task_request()
    task_id = uuid4()

    first, second = await asyncio.gather(
        repository.create_task(task_id, create),
        repository.create_task(uuid4(), create),
    )

    assert first.task_id == second.task_id
    assert (await repository.create_task(uuid4(), create)).task_id == first.task_id


@pytest.mark.asyncio
async def test_postgres_concurrent_message_and_event_replays_are_idempotent(
    repository: LearningRepository,
) -> None:
    create = create_task_request()
    task_id = uuid4()
    await repository.create_task(task_id, create)
    message = UserMessageRequest(message_id=f"msg-{uuid4()}", content="并发提交的回答")
    batch = learning_event_batch()

    message_results = await asyncio.gather(
        repository.append_user_message(task_id, message),
        repository.append_user_message(task_id, message),
    )
    event_results = await asyncio.gather(
        repository.append_learning_events(task_id, batch),
        repository.append_learning_events(task_id, batch),
    )

    assert sorted(message_results) == [False, True]
    assert sorted(event_results) == [0, 1]


@pytest.mark.asyncio
async def test_repository_returns_entities_and_keeps_request_payload(
    repository: LearningRepository,
) -> None:
    from sqlalchemy import select

    from chapterflow.db.models import TaskIntake

    task_id = uuid4()
    request = create_task_request()
    task = await repository.create_task(task_id, request)
    loaded = await repository.get_task(task_id)

    assert isinstance(loaded, LearningTask)
    assert loaded.task_id == task.task_id
    assert loaded.status == TaskStatus.CREATED
    assert loaded.topic == request.topic
    assert await repository.get_latest_learner_state(task_id) is None
    assert await repository.get_latest_roadmap(task_id) is None
    assert await repository.get_evidence_batch(uuid4()) is None

    engine = create_postgres_engine(TEST_DATABASE_URL)
    try:
        async with create_session_factory(engine)() as session:
            intake = await session.scalar(
                select(TaskIntake).where(TaskIntake.input_id == request.input_id)
            )
            assert intake is not None
            assert intake.payload == request.model_dump(mode="json")
            assert "task_id" not in intake.payload
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_latest_snapshots_and_evidence_are_scoped_to_their_task(
    repository: LearningRepository,
) -> None:
    task_id, other_id = uuid4(), uuid4()
    await repository.create_task(task_id, create_task_request())
    await repository.create_task(other_id, create_task_request())
    first = await repository.append_learner_state(task_id, learner_state(1), ())
    second = await repository.append_learner_state(task_id, learner_state(2), ())
    await repository.append_roadmap_version(task_id, roadmap(1))
    latest_roadmap = await repository.append_roadmap_version(task_id, roadmap(2))

    latest_state = await repository.get_latest_learner_state(task_id)
    assert latest_state is not None
    assert latest_state.record_id == second.record_id
    assert latest_state.version == 2
    assert latest_state.competencies == [
        item.model_dump(mode="json") for item in learner_state(2).competencies
    ]
    batch = await repository.get_evidence_batch(first.record_id)
    assert batch is not None
    assert batch.learner_state_id == first.record_id
    assert batch.evidence == []
    loaded_roadmap = await repository.get_latest_roadmap(task_id)
    assert loaded_roadmap is not None
    assert loaded_roadmap.record_id == latest_roadmap.record_id
    assert await repository.get_latest_learner_state(other_id) is None
    assert await repository.get_latest_roadmap(other_id) is None


@pytest.mark.asyncio
async def test_missing_tasks_raise_instead_of_looking_like_empty_snapshots(
    repository: LearningRepository,
) -> None:
    for read in (
        repository.get_task,
        repository.get_latest_learner_state,
        repository.get_latest_roadmap,
    ):
        with pytest.raises(TaskNotFoundError):
            await read(uuid4())


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", list(EvidenceSourceKind))
async def test_evidence_sources_must_belong_to_the_same_task(
    repository: LearningRepository,
    kind: EvidenceSourceKind,
) -> None:
    task_id, other_id = uuid4(), uuid4()
    request = create_task_request()
    await repository.create_task(task_id, request)
    await repository.create_task(other_id, create_task_request())
    message = UserMessageRequest(message_id=f"msg-{uuid4()}", content="我了解一些协程。")
    events = learning_event_batch()
    await repository.append_user_message(task_id, message)
    await repository.append_learning_events(task_id, events)
    source_id = {
        EvidenceSourceKind.TASK_INTAKE: str(request.input_id),
        EvidenceSourceKind.USER_MESSAGE: message.message_id,
        EvidenceSourceKind.LEARNING_EVENT: events.events[0].event_id,
    }[kind]
    evidence = evidence_from(source_id).model_copy(
        update={
            "sources": (EvidenceSource(kind=kind, source_id=source_id),),
        }
    )
    state = learner_state(1, evidence_ids=(evidence.evidence_id,))

    with pytest.raises(UnknownEvidenceSourceError):
        await repository.append_learner_state(other_id, state, (evidence,))
    assert await repository.get_latest_learner_state(other_id) is None
    stored = await repository.append_learner_state(task_id, state, (evidence,))
    batch = await repository.get_evidence_batch(stored.record_id)
    assert batch is not None
    assert batch.evidence[0]["sources"] == [{"kind": kind.value, "source_id": source_id}]


@pytest.mark.asyncio
async def test_state_evidence_links_validate_history_without_consuming_failed_versions(
    repository: LearningRepository,
) -> None:
    task_id = uuid4()
    await repository.create_task(task_id, create_task_request())
    message = UserMessageRequest(message_id=f"msg-{uuid4()}", content="事件循环还不熟悉。")
    await repository.append_user_message(task_id, message)
    evidence = evidence_from(message.message_id)
    await repository.append_learner_state(
        task_id,
        learner_state(1, evidence_ids=(evidence.evidence_id,)),
        (evidence,),
    )
    next_state = learner_state(2, evidence_ids=(evidence.evidence_id,))
    with pytest.raises(IdempotencyConflictError):
        await repository.append_learner_state(task_id, next_state, (evidence,))
    with pytest.raises(UnknownEvidenceError):
        await repository.append_learner_state(
            task_id,
            learner_state(2, evidence_ids=("missing-evidence",)),
            (),
        )
    second = await repository.append_learner_state(task_id, next_state, ())
    assert second.version == 2
    assert second.competencies[0]["evidence_ids"] == [evidence.evidence_id]


@pytest.mark.asyncio
async def test_event_batch_conflict_does_not_store_its_earlier_events(
    repository: LearningRepository,
) -> None:
    task_id = uuid4()
    await repository.create_task(task_id, create_task_request())
    original = learning_event_batch()
    await repository.append_learning_events(task_id, original)
    new_event = learning_event_batch().events[0]
    conflicting = original.events[0].model_copy(update={"payload": {"answer": "C"}})
    batch = LearningEventBatchRequest(input_id=uuid4(), events=[new_event, conflicting])
    with pytest.raises(IdempotencyConflictError):
        await repository.append_learning_events(task_id, batch)
    corrected = batch.model_copy(update={"events": [new_event, original.events[0]]})
    assert await repository.append_learning_events(task_id, corrected) == 1
    assert await repository.append_learning_events(task_id, corrected) == 0


@pytest.mark.asyncio
async def test_task_creation_replays_intakes_persisted_before_the_refactor(
    repository: LearningRepository,
) -> None:
    from sqlalchemy import update

    from chapterflow.db.models import TaskIntake

    task_id = uuid4()
    request = create_task_request()
    await repository.create_task(task_id, request)
    legacy_payload = {"task_id": str(task_id), **request.model_dump(mode="json")}
    engine = create_postgres_engine(TEST_DATABASE_URL)
    try:
        async with create_session_factory(engine)() as session, session.begin():
            await session.execute(
                update(TaskIntake)
                .where(TaskIntake.input_id == request.input_id)
                .values(payload=legacy_payload)
            )
    finally:
        await engine.dispose()

    replay = await repository.create_task(uuid4(), request)
    assert replay.task_id == task_id
    assert replay.version == 1
    with pytest.raises(IdempotencyConflictError):
        await repository.create_task(
            uuid4(), request.model_copy(update={"learning_goal": "不同的目标"})
        )


@pytest.mark.asyncio
async def test_normalization_recovers_saved_events_and_produces_traceable_sources(
    repository: LearningRepository,
) -> None:
    task_id = uuid4()
    state: PlanningState = {
        "task_id": str(task_id),
        "run_id": str(uuid4()),
        "latest_user_input": create_task_request().model_dump(mode="json"),
    }
    await normalize_input(state, repository)
    batch = learning_event_batch()
    batch.events[0].occurred_at = datetime.fromisoformat("2026-10-16T18:00:00+08:00")
    # Identical transport duplicates are canonicalized before ORM insertion.
    batch.events.append(batch.events[0].model_copy(deep=True))
    state["latest_user_input"] = batch.model_dump(mode="json")
    first = await normalize_input(state, repository)
    recovered = await normalize_input(state, repository)
    assert recovered["is_duplicate"] is False
    assert recovered["normalized_input"] == first["normalized_input"]
    assert len(first["normalized_input"]["payload"]["events"]) == 1
    assert (
        first["normalized_input"]["payload"]["events"][0]["occurred_at"] == "2026-10-16T10:00:00Z"
    )

    evidence = Evidence(
        evidence_id=f"evidence-{uuid4()}",
        kind=EvidenceKind.CHAPTER_INTERACTION,
        summary="测试后续节点能引用已落库的学习事实。",
        confidence=0.6,
        sources=tuple(
            EvidenceSource.model_validate(source) for source in first["normalized_input"]["sources"]
        ),
    )
    stored = await repository.append_learner_state(
        task_id,
        learner_state(1, evidence_ids=(evidence.evidence_id,)),
        (evidence,),
    )
    assert stored.version == 1
    state["processed_input_keys"] = first["normalized_input"]["input_keys"]
    state["latest_user_input"]["input_id"] = str(uuid4())
    assert (await normalize_input(state, repository))["is_duplicate"] is True
    assert (await repository.get_latest_learner_state(task_id)).version == 1


@pytest.mark.asyncio
async def test_normalized_message_replay_still_rejects_conflicting_content(
    repository: LearningRepository,
) -> None:
    task_id = uuid4()
    await repository.create_task(task_id, create_task_request())
    state: PlanningState = {
        "task_id": str(task_id),
        "latest_user_input": {"message_id": f"msg-{uuid4()}", "content": "  我还不了解协程。  "},
    }
    first = await normalize_input(state, repository)
    assert first["normalized_input"]["payload"]["content"] == "我还不了解协程。"
    state["processed_input_keys"] = first["normalized_input"]["input_keys"]
    assert (await normalize_input(state, repository))["is_duplicate"] is True
    state["latest_user_input"]["content"] = "内容发生变化"
    with pytest.raises(IdempotencyConflictError):
        await normalize_input(state, repository)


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
                event_id=f"event-{uuid4()}",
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


def evidence_from(source_id: str) -> Evidence:
    return Evidence(
        evidence_id=f"evidence-{uuid4()}",
        kind=EvidenceKind.CONVERSATION_RESPONSE,
        summary="用户还不能解释事件循环。",
        sources=(EvidenceSource(kind=EvidenceSourceKind.USER_MESSAGE, source_id=source_id),),
        confidence=0.8,
    )


def learner_state(
    version: int,
    *,
    evidence_ids: tuple[str, ...] = (),
) -> LearnerState:
    return LearnerState(
        version=version,
        summary_markdown="用户理解协程，但还不能解释事件循环。",
        competencies=(
            CompetencyState(
                competency_id="event-loop",
                name="解释事件循环",
                mastery_status=MasteryStatus.DEVELOPING,
                confidence=0.6,
                evidence_ids=evidence_ids,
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
