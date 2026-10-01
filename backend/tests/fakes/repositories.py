from datetime import UTC, datetime
from uuid import UUID, uuid4

from chapterflow.contracts.learning_event import LearningEventBatchInput
from chapterflow.contracts.transport import UserMessageInput
from chapterflow.learning_model.models import (
    Evidence,
    EvidenceSourceKind,
    LearnerState,
    Roadmap,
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


class FakeProductRepository:
    def __init__(self) -> None:
        self._tasks: dict[UUID, LearningTask] = {}
        self._create_commands: dict[UUID, CreateLearningTask] = {}
        self._create_task_ids: dict[UUID, UUID] = {}
        self._messages: dict[str, tuple[UUID, UserMessageInput]] = {}
        self._event_batches: dict[UUID, tuple[UUID, LearningEventBatchInput]] = {}
        self._events: dict[str, tuple[UUID, object]] = {}
        self._learner_states: dict[UUID, list[StoredLearnerState]] = {}
        self._roadmaps: dict[UUID, dict[int, StoredRoadmapVersion]] = {}

    async def create_task(self, command: CreateLearningTask) -> CreateTaskResult:
        existing_command = self._create_commands.get(command.input_id)
        if existing_command is not None:
            if existing_command != command:
                raise IdempotencyConflictError("input_id was reused with different task content")
            return CreateTaskResult(
                task=self._tasks[self._create_task_ids[command.input_id]],
                created=False,
            )
        if command.task_id in self._tasks:
            raise IdempotencyConflictError("task_id already exists")

        now = datetime.now(UTC)
        task = LearningTask(
            task_id=command.task_id,
            topic=command.topic,
            learning_goal=command.learning_goal,
            status=TaskStatus.CREATED,
            version=1,
            created_at=now,
            updated_at=now,
        )
        self._tasks[command.task_id] = task
        self._create_commands[command.input_id] = command
        self._create_task_ids[command.input_id] = command.task_id
        return CreateTaskResult(task=task, created=True)

    async def get_task_context(self, task_id: UUID) -> TaskContext:
        task = self._task(task_id)
        states = self._learner_states.get(task_id, [])
        roadmaps = self._roadmaps.get(task_id, {})
        latest_roadmap = roadmaps[max(roadmaps)] if roadmaps else None
        return TaskContext(
            task=task,
            latest_learner_state=states[-1] if states else None,
            latest_roadmap=latest_roadmap,
        )

    async def append_user_message(
        self,
        task_id: UUID,
        message: UserMessageInput,
    ) -> bool:
        self._task(task_id)
        existing = self._messages.get(message.message_id)
        if existing is not None:
            if existing != (task_id, message):
                raise IdempotencyConflictError(
                    "message_id was reused with different message content"
                )
            return False
        self._messages[message.message_id] = (task_id, message)
        return True

    async def append_learning_events(
        self,
        task_id: UUID,
        batch: LearningEventBatchInput,
    ) -> int:
        self._task(task_id)
        existing_batch = self._event_batches.get(batch.input_id)
        if existing_batch is not None:
            if existing_batch != (task_id, batch):
                raise IdempotencyConflictError(
                    "input_id was reused with a different learning event batch"
                )
            return 0

        accepted = 0
        for event in batch.events:
            existing_event = self._events.get(event.event_id)
            if existing_event is not None:
                if existing_event != (task_id, event):
                    raise IdempotencyConflictError(
                        "event_id was reused with different learning event content"
                    )
                continue
            self._events[event.event_id] = (task_id, event)
            accepted += 1
        self._event_batches[batch.input_id] = (task_id, batch)
        return accepted

    async def append_learner_state(
        self,
        task_id: UUID,
        state: LearnerState,
        evidence: tuple[Evidence, ...],
    ) -> StoredLearnerState:
        self._task(task_id)
        states = self._learner_states.setdefault(task_id, [])
        expected_version = len(states) + 1
        if state.version != expected_version:
            raise VersionConflictError(
                f"expected learner state version {expected_version}, got {state.version}"
            )
        self._validate_evidence_sources(task_id, evidence)
        self._validate_evidence_links(task_id, state, evidence)
        stored = StoredLearnerState(
            record_id=uuid4(),
            task_id=task_id,
            state=state,
            evidence=evidence,
            created_at=datetime.now(UTC),
        )
        states.append(stored)
        return stored

    async def append_roadmap_version(
        self,
        task_id: UUID,
        roadmap: Roadmap,
    ) -> StoredRoadmapVersion:
        self._task(task_id)
        roadmaps = self._roadmaps.setdefault(task_id, {})
        expected_version = len(roadmaps) + 1
        if roadmap.version != expected_version:
            raise VersionConflictError(
                f"expected roadmap version {expected_version}, got {roadmap.version}"
            )
        stored = StoredRoadmapVersion(
            record_id=uuid4(),
            task_id=task_id,
            roadmap=roadmap,
            created_at=datetime.now(UTC),
        )
        roadmaps[roadmap.version] = stored
        return stored

    async def get_roadmap_version(
        self,
        task_id: UUID,
        version: int,
    ) -> StoredRoadmapVersion:
        self._task(task_id)
        try:
            return self._roadmaps[task_id][version]
        except KeyError as error:
            raise TaskNotFoundError(
                f"roadmap version {version} not found for task {task_id}"
            ) from error

    async def claim_run(
        self,
        task_id: UUID,
        run_id: UUID,
        expected_version: int,
    ) -> LearningTask:
        task = self._task(task_id)
        if task.version != expected_version:
            raise VersionConflictError(
                f"expected task version {expected_version}, got {task.version}"
            )
        if task.active_run_id is not None:
            raise ActiveRunConflictError(f"task {task_id} already has an active run")
        updated = task.model_copy(
            update={
                "active_run_id": run_id,
                "status": TaskStatus.RUNNING,
                "version": task.version + 1,
                "updated_at": datetime.now(UTC),
            }
        )
        self._tasks[task_id] = updated
        return updated

    async def finish_run(
        self,
        task_id: UUID,
        run_id: UUID,
        status: TaskStatus,
    ) -> LearningTask:
        task = self._task(task_id)
        if task.active_run_id != run_id:
            raise ActiveRunConflictError(f"run {run_id} does not own task {task_id}")
        updated = task.model_copy(
            update={
                "active_run_id": None,
                "status": status,
                "version": task.version + 1,
                "updated_at": datetime.now(UTC),
            }
        )
        self._tasks[task_id] = updated
        return updated

    def _task(self, task_id: UUID) -> LearningTask:
        try:
            return self._tasks[task_id]
        except KeyError as error:
            raise TaskNotFoundError(f"task {task_id} not found") from error

    def _validate_evidence_sources(
        self,
        task_id: UUID,
        evidence: tuple[Evidence, ...],
    ) -> None:
        for item in evidence:
            for source in item.sources:
                found = False
                if source.kind is EvidenceSourceKind.TASK_INTAKE:
                    found = any(
                        str(input_id) == source.source_id
                        and self._create_task_ids[input_id] == task_id
                        for input_id in self._create_commands
                    )
                elif source.kind is EvidenceSourceKind.USER_MESSAGE:
                    found = source.source_id in self._messages and (
                        self._messages[source.source_id][0] == task_id
                    )
                elif source.kind is EvidenceSourceKind.LEARNING_EVENT:
                    found = source.source_id in self._events and (
                        self._events[source.source_id][0] == task_id
                    )
                if not found:
                    raise UnknownEvidenceSourceError(
                        f"unknown {source.kind} source {source.source_id} for task {task_id}"
                    )

    def _validate_evidence_links(
        self,
        task_id: UUID,
        state: LearnerState,
        evidence: tuple[Evidence, ...],
    ) -> None:
        known_ids = {
            item.evidence_id
            for stored in self._learner_states.get(task_id, [])
            for item in stored.evidence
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
