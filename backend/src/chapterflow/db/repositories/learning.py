from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from chapterflow.api.schemas.learning_events import (
    ChapterLearningEvent,
    InteractionLearningEvent,
    LearningEventBatchRequest,
)
from chapterflow.api.schemas.learning_tasks import StartLearningTaskRequest
from chapterflow.api.schemas.messages import UserMessageRequest
from chapterflow.db.models import (
    EvidenceBatch,
    LearnerStateSnapshot,
    LearningEvent,
    LearningEventBatch,
    LearningTask,
    RoadmapVersion,
    TaskIntake,
    UserMessage,
)
from chapterflow.db.repositories.errors import (
    ActiveRunConflictError,
    IdempotencyConflictError,
    TaskNotFoundError,
    UnknownEvidenceError,
    UnknownEvidenceSourceError,
    VersionConflictError,
)
from chapterflow.domain.enums import TaskStatus
from chapterflow.domain.evidence import Evidence, EvidenceSourceKind
from chapterflow.domain.learner_states import LearnerState
from chapterflow.domain.roadmaps import Roadmap


class LearningRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def create_task(
        self,
        task_id: UUID,
        request: StartLearningTaskRequest,
    ) -> LearningTask:
        try:
            return await self._create_task_once(task_id, request)
        except IntegrityError:
            return await self._resolve_create_replay(request)

    async def _create_task_once(
        self,
        task_id: UUID,
        request: StartLearningTaskRequest,
    ) -> LearningTask:
        payload = request.model_dump(mode="json")
        async with self._session_factory() as session, session.begin():
            intake = await session.get(TaskIntake, request.input_id)
            if intake is not None:
                if not self._intake_matches_request(intake, request):
                    raise IdempotencyConflictError(
                        "input_id was reused with different task content"
                    )
                return await self._require_task(session, intake.task_id)
            if await session.get(LearningTask, task_id) is not None:
                raise IdempotencyConflictError("task_id already exists")

            now = datetime.now(UTC)
            task = LearningTask(
                task_id=task_id,
                topic=request.topic,
                learning_goal=request.learning_goal,
                status=TaskStatus.CREATED,
                version=1,
                active_run_id=None,
                created_at=now,
                updated_at=now,
            )
            session.add(task)
            await session.flush()
            session.add(
                TaskIntake(
                    input_id=request.input_id,
                    task_id=task_id,
                    payload=payload,
                    created_at=now,
                )
            )
            await session.flush()
            return task

    async def _resolve_create_replay(
        self,
        request: StartLearningTaskRequest,
    ) -> LearningTask:
        async with self._session_factory() as session:
            intake = await session.get(TaskIntake, request.input_id)
            if intake is None or not self._intake_matches_request(intake, request):
                raise IdempotencyConflictError(
                    "task_id or input_id was reused with different task content"
                )
            return await self._require_task(session, intake.task_id)

    @staticmethod
    def _intake_matches_request(intake: TaskIntake, request: StartLearningTaskRequest) -> bool:
        payload = request.model_dump(mode="json")
        # Before the refactor, intake also persisted the server-assigned task ID.
        legacy_payload = {"task_id": str(intake.task_id), **payload}
        return intake.payload == payload or intake.payload == legacy_payload

    async def get_task(self, task_id: UUID) -> LearningTask:
        async with self._session_factory() as session:
            return await self._require_task(session, task_id)

    async def get_latest_learner_state(
        self,
        task_id: UUID,
    ) -> LearnerStateSnapshot | None:
        async with self._session_factory() as session:
            await self._require_task(session, task_id)
            return await session.scalar(self._latest_state_query(task_id))

    async def get_evidence_batch(
        self,
        learner_state_id: UUID,
    ) -> EvidenceBatch | None:
        async with self._session_factory() as session:
            return await session.scalar(
                select(EvidenceBatch).where(
                    EvidenceBatch.learner_state_id == learner_state_id,
                )
            )

    async def get_latest_roadmap(self, task_id: UUID) -> RoadmapVersion | None:
        async with self._session_factory() as session:
            await self._require_task(session, task_id)
            return await session.scalar(self._latest_roadmap_query(task_id))

    async def append_user_message(
        self,
        task_id: UUID,
        message: UserMessageRequest,
    ) -> bool:
        try:
            return await self._append_user_message_once(task_id, message)
        except IntegrityError:
            return await self._resolve_message_replay(task_id, message)

    async def _append_user_message_once(
        self,
        task_id: UUID,
        message: UserMessageRequest,
    ) -> bool:
        async with self._session_factory() as session, session.begin():
            await self._require_task(session, task_id)
            existing = await session.get(UserMessage, message.message_id)
            if existing is not None:
                if self._message_payload(existing) != message.model_dump(mode="json") or (
                    existing.task_id != task_id
                ):
                    raise IdempotencyConflictError(
                        "message_id was reused with different message content"
                    )
                return False
            session.add(
                UserMessage(
                    message_id=message.message_id,
                    task_id=task_id,
                    reply_to_message_id=message.reply_to_message_id,
                    content=message.content,
                    created_at=datetime.now(UTC),
                )
            )
            return True

    async def _resolve_message_replay(
        self,
        task_id: UUID,
        message: UserMessageRequest,
    ) -> bool:
        async with self._session_factory() as session:
            existing = await session.get(UserMessage, message.message_id)
            if (
                existing is None
                or existing.task_id != task_id
                or (self._message_payload(existing) != message.model_dump(mode="json"))
            ):
                raise IdempotencyConflictError(
                    "message_id was reused with different message content"
                )
            return False

    async def append_learning_events(
        self,
        task_id: UUID,
        batch: LearningEventBatchRequest,
    ) -> int:
        try:
            return await self._append_learning_events_once(task_id, batch)
        except IntegrityError as error:
            async with self._session_factory() as session:
                existing = await session.get(LearningEventBatch, batch.input_id)
                if existing is not None:
                    if existing.task_id != task_id or existing.payload != (
                        batch.model_dump(mode="json")
                    ):
                        raise IdempotencyConflictError(
                            "input_id was reused with a different learning event batch"
                        ) from error
                    return 0
            return await self._append_learning_events_once(task_id, batch)

    async def _append_learning_events_once(
        self,
        task_id: UUID,
        batch: LearningEventBatchRequest,
    ) -> int:
        batch_payload = batch.model_dump(mode="json")
        async with self._session_factory() as session, session.begin():
            await self._require_task(session, task_id)
            existing_batch = await session.get(LearningEventBatch, batch.input_id)
            if existing_batch is not None:
                if existing_batch.task_id != task_id or existing_batch.payload != batch_payload:
                    raise IdempotencyConflictError(
                        "input_id was reused with a different learning event batch"
                    )
                return 0

            accepted_events: list[InteractionLearningEvent | ChapterLearningEvent] = []
            for event in batch.events:
                existing = await session.get(LearningEvent, event.event_id)
                if existing is not None:
                    if existing.task_id != task_id or self._event_payload(existing) != (
                        event.model_dump(mode="json")
                    ):
                        raise IdempotencyConflictError(
                            "event_id was reused with different learning event content"
                        )
                    continue
                accepted_events.append(event)

            now = datetime.now(UTC)
            session.add(
                LearningEventBatch(
                    input_id=batch.input_id,
                    task_id=task_id,
                    payload=batch_payload,
                    created_at=now,
                )
            )
            # Persist the parent before events; mapper names must not decide insert order.
            await session.flush()
            for event in accepted_events:
                interaction_id = None
                attempt = None
                if isinstance(event, InteractionLearningEvent):
                    interaction_id = event.interaction_id
                    attempt = event.attempt
                session.add(
                    LearningEvent(
                        event_id=event.event_id,
                        batch_input_id=batch.input_id,
                        task_id=task_id,
                        occurred_at=event.occurred_at,
                        event_type=event.type,
                        chapter_id=event.chapter_id,
                        chapter_version=event.chapter_version,
                        interaction_id=interaction_id,
                        attempt=attempt,
                        payload=event.payload,
                        created_at=now,
                    )
                )
            return len(accepted_events)

    async def append_learner_state(
        self,
        task_id: UUID,
        state: LearnerState,
        evidence: tuple[Evidence, ...],
    ) -> LearnerStateSnapshot:
        async with self._session_factory() as session, session.begin():
            await self._lock_task(session, task_id)
            latest = await session.scalar(self._latest_state_query(task_id))
            expected_version = 1 if latest is None else latest.version + 1
            if state.version != expected_version:
                raise VersionConflictError(
                    f"expected learner state version {expected_version}, got {state.version}"
                )
            await self._validate_evidence_sources(session, task_id, evidence)
            await self._validate_evidence_links(session, task_id, state, evidence)

            now = datetime.now(UTC)
            record_id = uuid4()
            row = LearnerStateSnapshot(
                record_id=record_id,
                task_id=task_id,
                version=state.version,
                summary_markdown=state.summary_markdown,
                competencies=[item.model_dump(mode="json") for item in state.competencies],
                created_at=now,
            )
            session.add(row)
            await session.flush()
            session.add(
                EvidenceBatch(
                    record_id=uuid4(),
                    task_id=task_id,
                    learner_state_id=record_id,
                    evidence=[item.model_dump(mode="json") for item in evidence],
                    created_at=now,
                )
            )
            await session.flush()
            return row

    async def append_roadmap_version(
        self,
        task_id: UUID,
        roadmap: Roadmap,
    ) -> RoadmapVersion:
        async with self._session_factory() as session, session.begin():
            await self._lock_task(session, task_id)
            latest = await session.scalar(self._latest_roadmap_query(task_id))
            expected_version = 1 if latest is None else latest.version + 1
            if roadmap.version != expected_version:
                raise VersionConflictError(
                    f"expected roadmap version {expected_version}, got {roadmap.version}"
                )
            now = datetime.now(UTC)
            row = RoadmapVersion(
                record_id=uuid4(),
                task_id=task_id,
                version=roadmap.version,
                learning_goal=roadmap.learning_goal,
                nodes=[item.model_dump(mode="json") for item in roadmap.nodes],
                created_at=now,
            )
            session.add(row)
            await session.flush()
            return row

    async def get_roadmap_version(
        self,
        task_id: UUID,
        version: int,
    ) -> RoadmapVersion:
        async with self._session_factory() as session:
            await self._require_task(session, task_id)
            row = await session.scalar(
                select(RoadmapVersion).where(
                    RoadmapVersion.task_id == task_id,
                    RoadmapVersion.version == version,
                )
            )
            if row is None:
                raise TaskNotFoundError(f"roadmap version {version} not found for task {task_id}")
            return row

    async def claim_run(
        self,
        task_id: UUID,
        run_id: UUID,
        expected_version: int,
    ) -> LearningTask:
        async with self._session_factory() as session, session.begin():
            task = await self._lock_task(session, task_id)
            if task.version != expected_version:
                raise VersionConflictError(
                    f"expected task version {expected_version}, got {task.version}"
                )
            if task.active_run_id is not None:
                raise ActiveRunConflictError(f"task {task_id} already has an active run")
            task.active_run_id = run_id
            task.status = TaskStatus.RUNNING
            task.version += 1
            task.updated_at = datetime.now(UTC)
            await session.flush()
            return task

    async def finish_run(
        self,
        task_id: UUID,
        run_id: UUID,
        status: TaskStatus,
    ) -> LearningTask:
        async with self._session_factory() as session, session.begin():
            task = await self._lock_task(session, task_id)
            if task.active_run_id != run_id:
                raise ActiveRunConflictError(f"run {run_id} does not own task {task_id}")
            task.active_run_id = None
            task.status = status
            task.version += 1
            task.updated_at = datetime.now(UTC)
            await session.flush()
            return task

    async def _require_task(self, session: AsyncSession, task_id: UUID) -> LearningTask:
        task = await session.get(LearningTask, task_id)
        if task is None:
            raise TaskNotFoundError(f"task {task_id} not found")
        return task

    async def _lock_task(self, session: AsyncSession, task_id: UUID) -> LearningTask:
        task = await session.scalar(
            select(LearningTask).where(LearningTask.task_id == task_id).with_for_update()
        )
        if task is None:
            raise TaskNotFoundError(f"task {task_id} not found")
        return task

    async def _validate_evidence_sources(
        self,
        session: AsyncSession,
        task_id: UUID,
        evidence: tuple[Evidence, ...],
    ) -> None:
        for item in evidence:
            for source in item.sources:
                found = False
                if source.kind is EvidenceSourceKind.TASK_INTAKE:
                    try:
                        input_id = UUID(source.source_id)
                    except ValueError:
                        input_id = None
                    if input_id is not None:
                        row = await session.get(TaskIntake, input_id)
                        found = row is not None and row.task_id == task_id
                elif source.kind is EvidenceSourceKind.USER_MESSAGE:
                    row = await session.get(UserMessage, source.source_id)
                    found = row is not None and row.task_id == task_id
                elif source.kind is EvidenceSourceKind.LEARNING_EVENT:
                    row = await session.get(LearningEvent, source.source_id)
                    found = row is not None and row.task_id == task_id
                if not found:
                    raise UnknownEvidenceSourceError(
                        f"unknown {source.kind} source {source.source_id} for task {task_id}"
                    )

    async def _validate_evidence_links(
        self,
        session: AsyncSession,
        task_id: UUID,
        state: LearnerState,
        evidence: tuple[Evidence, ...],
    ) -> None:
        existing_batches = (
            await session.scalars(select(EvidenceBatch).where(EvidenceBatch.task_id == task_id))
        ).all()
        known_ids = {
            str(item["evidence_id"]) for batch in existing_batches for item in batch.evidence
        }
        new_ids = [item.evidence_id for item in evidence]
        if len(new_ids) != len(set(new_ids)) or known_ids.intersection(new_ids):
            raise IdempotencyConflictError("evidence_id must be unique within a task")
        known_ids.update(new_ids)
        referenced_ids = {
            evidence_id
            for competency in state.competencies
            for evidence_id in competency.evidence_ids
        }
        missing_ids = referenced_ids - known_ids
        if missing_ids:
            missing = ", ".join(sorted(missing_ids))
            raise UnknownEvidenceError(f"unknown evidence ids for task {task_id}: {missing}")

    @staticmethod
    def _latest_state_query(task_id: UUID) -> Select[LearnerStateSnapshot]:
        return (
            select(LearnerStateSnapshot)
            .where(LearnerStateSnapshot.task_id == task_id)
            .order_by(LearnerStateSnapshot.version.desc())
            .limit(1)
        )

    @staticmethod
    def _latest_roadmap_query(task_id: UUID) -> Select[RoadmapVersion]:
        return (
            select(RoadmapVersion)
            .where(RoadmapVersion.task_id == task_id)
            .order_by(RoadmapVersion.version.desc())
            .limit(1)
        )

    @staticmethod
    def _message_payload(row: UserMessage) -> dict[str, str | None]:
        return {
            "message_id": row.message_id,
            "reply_to_message_id": row.reply_to_message_id,
            "content": row.content,
        }

    @staticmethod
    def _event_payload(row: LearningEvent) -> dict[str, object]:
        payload: dict[str, object] = {
            "event_id": row.event_id,
            "occurred_at": row.occurred_at.isoformat().replace("+00:00", "Z"),
            "type": row.event_type,
            "chapter_id": row.chapter_id,
            "chapter_version": row.chapter_version,
            "payload": row.payload,
        }
        if row.interaction_id is not None:
            payload["interaction_id"] = row.interaction_id
        if row.attempt is not None:
            payload["attempt"] = row.attempt
        return payload
