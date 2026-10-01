import asyncio
import os
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config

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
    CreateLearningTask,
    IdempotencyConflictError,
    ProductRepository,
    TaskStatus,
    UnknownEvidenceSourceError,
    VersionConflictError,
)
from chapterflow.persistence.postgres import create_postgres_engine, create_session_factory
from chapterflow.persistence.repositories import PostgresProductRepository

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
async def repository() -> AsyncIterator[ProductRepository]:
    engine = create_postgres_engine(TEST_DATABASE_URL)
    yield PostgresProductRepository(create_session_factory(engine))
    await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_keeps_task_inputs_messages_and_events_idempotent(
    repository: ProductRepository,
) -> None:
    create = create_task_command()
    first = await repository.create_task(create)
    replay = await repository.create_task(create)
    message = UserMessageInput(message_id=f"msg-{uuid4()}", content="我还不能解释事件循环。")
    batch = learning_event_batch()

    assert first.created is True
    assert replay.created is False
    assert await repository.append_user_message(create.task_id, message) is True
    assert await repository.append_user_message(create.task_id, message) is False
    assert await repository.append_learning_events(create.task_id, batch) == 1
    assert await repository.append_learning_events(create.task_id, batch) == 0

    with pytest.raises(IdempotencyConflictError):
        await repository.create_task(
            create.model_copy(update={"learning_goal": "复用 input_id 的不同目标"})
        )


@pytest.mark.asyncio
async def test_postgres_persists_traceable_evidence_and_versioned_snapshots(
    repository: ProductRepository,
) -> None:
    create = create_task_command()
    await repository.create_task(create)
    message = UserMessageInput(message_id=f"msg-{uuid4()}", content="事件循环还不熟悉。")

    with pytest.raises(UnknownEvidenceSourceError):
        await repository.append_learner_state(
            create.task_id,
            learner_state(1),
            (evidence_from("missing-message"),),
        )

    await repository.append_user_message(create.task_id, message)
    evidence = evidence_from(message.message_id)
    state = await repository.append_learner_state(
        create.task_id,
        learner_state(1, evidence_ids=(evidence.evidence_id,)),
        (evidence,),
    )
    roadmap_v1 = await repository.append_roadmap_version(create.task_id, roadmap(1))
    roadmap_v2 = await repository.append_roadmap_version(create.task_id, roadmap(2))
    context = await repository.get_task_context(create.task_id)

    assert state.evidence[0].sources[0].source_id == message.message_id
    assert context.latest_learner_state == state
    assert context.latest_roadmap == roadmap_v2
    assert (await repository.get_roadmap_version(create.task_id, 1)) == roadmap_v1

    with pytest.raises(VersionConflictError):
        await repository.append_roadmap_version(create.task_id, roadmap(2))


@pytest.mark.asyncio
async def test_postgres_run_claim_and_finish_use_short_transactions(
    repository: ProductRepository,
) -> None:
    create = create_task_command()
    created = await repository.create_task(create)
    run_id = uuid4()

    claimed = await repository.claim_run(create.task_id, run_id, created.task.version)
    finished = await repository.finish_run(
        create.task_id,
        run_id,
        TaskStatus.PLANNING_READY,
    )

    assert claimed.version == 2
    assert finished.version == 3
    assert finished.active_run_id is None


@pytest.mark.asyncio
async def test_postgres_concurrent_task_replay_is_idempotent(
    repository: ProductRepository,
) -> None:
    create = create_task_command()

    first, second = await asyncio.gather(
        repository.create_task(create),
        repository.create_task(create),
    )

    assert sorted((first.created, second.created)) == [False, True]
    assert first.task.task_id == second.task.task_id


@pytest.mark.asyncio
async def test_postgres_concurrent_message_and_event_replays_are_idempotent(
    repository: ProductRepository,
) -> None:
    create = create_task_command()
    await repository.create_task(create)
    message = UserMessageInput(message_id=f"msg-{uuid4()}", content="并发提交的回答")
    batch = learning_event_batch()

    message_results = await asyncio.gather(
        repository.append_user_message(create.task_id, message),
        repository.append_user_message(create.task_id, message),
    )
    event_results = await asyncio.gather(
        repository.append_learning_events(create.task_id, batch),
        repository.append_learning_events(create.task_id, batch),
    )

    assert sorted(message_results) == [False, True]
    assert sorted(event_results) == [0, 1]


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
        sources=(
            EvidenceSource(kind=EvidenceSourceKind.USER_MESSAGE, source_id=source_id),
        ),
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
