from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from chapterflow.contracts.learning_event import (
    ChapterLearningEvent,
    InteractionLearningEvent,
    LearningEventBatchInput,
)
from chapterflow.contracts.transport import UserMessageInput
from chapterflow.learning_model.models import (
    CompetencyState,
    Evidence,
    EvidenceSourceKind,
    LearnerState,
    Roadmap,
    RoadmapNode,
)
from chapterflow.learning_model.repositories import (
    ActiveRunConflictError,
    CreateLearningTask,
    CreateTaskResult,
    IdempotencyConflictError,
    LearningTask,
    StoredLearnerState,
    StoredRoadmapVersion,
    TaskContext,
    TaskNotFoundError,
    TaskStatus,
    UnknownEvidenceError,
    UnknownEvidenceSourceError,
    VersionConflictError,
)
from chapterflow.persistence.models import (
    EvidenceBatchRow,
    LearnerStateRow,
    LearningEventBatchRow,
    LearningEventRow,
    LearningTaskRow,
    RoadmapVersionRow,
    TaskIntakeRow,
    UserMessageRow,
)


class PostgresProductRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def create_task(self, command: CreateLearningTask) -> CreateTaskResult:
        try:
            return await self._create_task_once(command)
        except IntegrityError:
            return await self._resolve_create_replay(command)

    async def _create_task_once(self, command: CreateLearningTask) -> CreateTaskResult:
        payload = command.model_dump(mode="json")
        async with self._session_factory() as session, session.begin():
            intake = await session.get(TaskIntakeRow, command.input_id)
            if intake is not None:
                if intake.payload != payload:
                    raise IdempotencyConflictError(
                        "input_id was reused with different task content"
                    )
                task = await self._require_task(session, intake.task_id)
                return CreateTaskResult(task=self._to_task(task), created=False)
            if await session.get(LearningTaskRow, command.task_id) is not None:
                raise IdempotencyConflictError("task_id already exists")

            now = datetime.now(UTC)
            task = LearningTaskRow(
                task_id=command.task_id,
                topic=command.topic,
                learning_goal=command.learning_goal,
                status=TaskStatus.CREATED,
                version=1,
                active_run_id=None,
                created_at=now,
                updated_at=now,
            )
            session.add(task)
            session.add(
                TaskIntakeRow(
                    input_id=command.input_id,
                    task_id=command.task_id,
                    payload=payload,
                    created_at=now,
                )
            )
            await session.flush()
            return CreateTaskResult(task=self._to_task(task), created=True)

    async def _resolve_create_replay(
        self,
        command: CreateLearningTask,
    ) -> CreateTaskResult:
        async with self._session_factory() as session:
            intake = await session.get(TaskIntakeRow, command.input_id)
            if intake is None or intake.payload != command.model_dump(mode="json"):
                raise IdempotencyConflictError(
                    "task_id or input_id was reused with different task content"
                )
            task = await self._require_task(session, intake.task_id)
            return CreateTaskResult(task=self._to_task(task), created=False)

    async def get_task_context(self, task_id: UUID) -> TaskContext:
        async with self._session_factory() as session:
            task = await self._require_task(session, task_id)
            state_row = await session.scalar(self._latest_state_query(task_id))
            roadmap_row = await session.scalar(self._latest_roadmap_query(task_id))
            state = await self._stored_state(session, state_row) if state_row else None
            roadmap = self._stored_roadmap(roadmap_row) if roadmap_row else None
            return TaskContext(
                task=self._to_task(task),
                latest_learner_state=state,
                latest_roadmap=roadmap,
            )

    async def append_user_message(
        self,
        task_id: UUID,
        message: UserMessageInput,
    ) -> bool:
        try:
            return await self._append_user_message_once(task_id, message)
        except IntegrityError:
            return await self._resolve_message_replay(task_id, message)

    async def _append_user_message_once(
        self,
        task_id: UUID,
        message: UserMessageInput,
    ) -> bool:
        async with self._session_factory() as session, session.begin():
            await self._require_task(session, task_id)
            existing = await session.get(UserMessageRow, message.message_id)
            if existing is not None:
                if self._message_payload(existing) != message.model_dump(mode="json") or (
                    existing.task_id != task_id
                ):
                    raise IdempotencyConflictError(
                        "message_id was reused with different message content"
                    )
                return False
            session.add(
                UserMessageRow(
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
        message: UserMessageInput,
    ) -> bool:
        async with self._session_factory() as session:
            existing = await session.get(UserMessageRow, message.message_id)
            if existing is None or existing.task_id != task_id or (
                self._message_payload(existing) != message.model_dump(mode="json")
            ):
                raise IdempotencyConflictError(
                    "message_id was reused with different message content"
                )
            return False

    async def append_learning_events(
        self,
        task_id: UUID,
        batch: LearningEventBatchInput,
    ) -> int:
        try:
            return await self._append_learning_events_once(task_id, batch)
        except IntegrityError as error:
            async with self._session_factory() as session:
                existing = await session.get(LearningEventBatchRow, batch.input_id)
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
        batch: LearningEventBatchInput,
    ) -> int:
        batch_payload = batch.model_dump(mode="json")
        async with self._session_factory() as session, session.begin():
            await self._require_task(session, task_id)
            existing_batch = await session.get(LearningEventBatchRow, batch.input_id)
            if existing_batch is not None:
                if existing_batch.task_id != task_id or existing_batch.payload != batch_payload:
                    raise IdempotencyConflictError(
                        "input_id was reused with a different learning event batch"
                    )
                return 0

            accepted_events: list[InteractionLearningEvent | ChapterLearningEvent] = []
            for event in batch.events:
                existing = await session.get(LearningEventRow, event.event_id)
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
                LearningEventBatchRow(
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
                    LearningEventRow(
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
    ) -> StoredLearnerState:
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
            session.add(
                LearnerStateRow(
                    record_id=record_id,
                    task_id=task_id,
                    version=state.version,
                    summary_markdown=state.summary_markdown,
                    competencies=[
                        item.model_dump(mode="json") for item in state.competencies
                    ],
                    created_at=now,
                )
            )
            await session.flush()
            session.add(
                EvidenceBatchRow(
                    record_id=uuid4(),
                    task_id=task_id,
                    learner_state_id=record_id,
                    evidence=[item.model_dump(mode="json") for item in evidence],
                    created_at=now,
                )
            )
            await session.flush()
            return StoredLearnerState(
                record_id=record_id,
                task_id=task_id,
                state=state,
                evidence=evidence,
                created_at=now,
            )

    async def append_roadmap_version(
        self,
        task_id: UUID,
        roadmap: Roadmap,
    ) -> StoredRoadmapVersion:
        async with self._session_factory() as session, session.begin():
            await self._lock_task(session, task_id)
            latest = await session.scalar(self._latest_roadmap_query(task_id))
            expected_version = 1 if latest is None else latest.version + 1
            if roadmap.version != expected_version:
                raise VersionConflictError(
                    f"expected roadmap version {expected_version}, got {roadmap.version}"
                )
            now = datetime.now(UTC)
            row = RoadmapVersionRow(
                record_id=uuid4(),
                task_id=task_id,
                version=roadmap.version,
                learning_goal=roadmap.learning_goal,
                nodes=[item.model_dump(mode="json") for item in roadmap.nodes],
                created_at=now,
            )
            session.add(row)
            await session.flush()
            return self._stored_roadmap(row)

    async def get_roadmap_version(
        self,
        task_id: UUID,
        version: int,
    ) -> StoredRoadmapVersion:
        async with self._session_factory() as session:
            await self._require_task(session, task_id)
            row = await session.scalar(
                select(RoadmapVersionRow).where(
                    RoadmapVersionRow.task_id == task_id,
                    RoadmapVersionRow.version == version,
                )
            )
            if row is None:
                raise TaskNotFoundError(
                    f"roadmap version {version} not found for task {task_id}"
                )
            return self._stored_roadmap(row)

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
            return self._to_task(task)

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
            return self._to_task(task)

    async def _require_task(self, session: AsyncSession, task_id: UUID) -> LearningTaskRow:
        task = await session.get(LearningTaskRow, task_id)
        if task is None:
            raise TaskNotFoundError(f"task {task_id} not found")
        return task

    async def _lock_task(self, session: AsyncSession, task_id: UUID) -> LearningTaskRow:
        task = await session.scalar(
            select(LearningTaskRow)
            .where(LearningTaskRow.task_id == task_id)
            .with_for_update()
        )
        if task is None:
            raise TaskNotFoundError(f"task {task_id} not found")
        return task

    async def _stored_state(
        self,
        session: AsyncSession,
        row: LearnerStateRow,
    ) -> StoredLearnerState:
        evidence_row = await session.scalar(
            select(EvidenceBatchRow).where(EvidenceBatchRow.learner_state_id == row.record_id)
        )
        evidence = () if evidence_row is None else tuple(
            Evidence.model_validate(item) for item in evidence_row.evidence
        )
        state = LearnerState(
            version=row.version,
            summary_markdown=row.summary_markdown,
            competencies=tuple(
                CompetencyState.model_validate(item) for item in row.competencies
            ),
        )
        return StoredLearnerState(
            record_id=row.record_id,
            task_id=row.task_id,
            state=state,
            evidence=evidence,
            created_at=row.created_at,
        )

    def _stored_roadmap(self, row: RoadmapVersionRow) -> StoredRoadmapVersion:
        roadmap = Roadmap(
            version=row.version,
            learning_goal=row.learning_goal,
            nodes=tuple(
                RoadmapNode.model_validate(item) for item in row.nodes
            ),
        )
        return StoredRoadmapVersion(
            record_id=row.record_id,
            task_id=row.task_id,
            roadmap=roadmap,
            created_at=row.created_at,
        )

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
                        row = await session.get(TaskIntakeRow, input_id)
                        found = row is not None and row.task_id == task_id
                elif source.kind is EvidenceSourceKind.USER_MESSAGE:
                    row = await session.get(UserMessageRow, source.source_id)
                    found = row is not None and row.task_id == task_id
                elif source.kind is EvidenceSourceKind.LEARNING_EVENT:
                    row = await session.get(LearningEventRow, source.source_id)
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
            await session.scalars(
                select(EvidenceBatchRow).where(EvidenceBatchRow.task_id == task_id)
            )
        ).all()
        known_ids = {
            str(item["evidence_id"])
            for batch in existing_batches
            for item in batch.evidence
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
    def _latest_state_query(task_id: UUID) -> Select[LearnerStateRow]:
        return (
            select(LearnerStateRow)
            .where(LearnerStateRow.task_id == task_id)
            .order_by(LearnerStateRow.version.desc())
            .limit(1)
        )

    @staticmethod
    def _latest_roadmap_query(task_id: UUID) -> Select[RoadmapVersionRow]:
        return (
            select(RoadmapVersionRow)
            .where(RoadmapVersionRow.task_id == task_id)
            .order_by(RoadmapVersionRow.version.desc())
            .limit(1)
        )

    @staticmethod
    def _to_task(row: LearningTaskRow) -> LearningTask:
        return LearningTask(
            task_id=row.task_id,
            topic=row.topic,
            learning_goal=row.learning_goal,
            status=TaskStatus(row.status),
            version=row.version,
            active_run_id=row.active_run_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    @staticmethod
    def _message_payload(row: UserMessageRow) -> dict[str, str | None]:
        return {
            "message_id": row.message_id,
            "reply_to_message_id": row.reply_to_message_id,
            "content": row.content,
        }

    @staticmethod
    def _event_payload(row: LearningEventRow) -> dict[str, object]:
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
