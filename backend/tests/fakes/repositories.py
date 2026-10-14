from datetime import UTC, datetime
from uuid import UUID, uuid4

from chapterflow.api.schemas.learning_events import LearningEventBatchRequest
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
from chapterflow.domain.enums import TaskStatus
from chapterflow.domain.evidence import Evidence, EvidenceSourceKind
from chapterflow.domain.learner_states import LearnerState
from chapterflow.domain.roadmaps import Roadmap


class FakeLearningRepository:
    def __init__(self) -> None:
        self._tasks: dict[UUID, LearningTask] = {}
        self._create_requests: dict[UUID, StartLearningTaskRequest] = {}
        self._create_task_ids: dict[UUID, UUID] = {}
        self._messages: dict[str, tuple[UUID, UserMessageRequest]] = {}
        self._event_batches: dict[UUID, tuple[UUID, LearningEventBatchRequest]] = {}
        self._events: dict[str, tuple[UUID, object]] = {}
        self._learner_states: dict[UUID, list[LearnerStateSnapshot]] = {}
        self._roadmaps: dict[UUID, dict[int, RoadmapVersion]] = {}
        self._evidence_batches: dict[UUID, EvidenceBatch] = {}

    async def create_task(
        self,
        task_id: UUID,
        request: StartLearningTaskRequest,
    ) -> LearningTask:
        existing = self._create_requests.get(request.input_id)
        if existing is not None:
            if existing != request:
                raise IdempotencyConflictError("input_id was reused with different task content")
            return self._copy_task(self._tasks[self._create_task_ids[request.input_id]])
        if task_id in self._tasks:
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
        self._tasks[task_id] = task
        self._create_requests[request.input_id] = request
        self._create_task_ids[request.input_id] = task_id
        return self._copy_task(task)

    async def get_task(self, task_id: UUID) -> LearningTask:
        return self._copy_task(self._task(task_id))

    async def get_latest_learner_state(self, task_id: UUID) -> LearnerStateSnapshot | None:
        self._task(task_id)
        states = self._learner_states.get(task_id, [])
        return states[-1] if states else None

    async def get_evidence_batch(self, learner_state_id: UUID) -> EvidenceBatch | None:
        return self._evidence_batches.get(learner_state_id)

    async def get_latest_roadmap(self, task_id: UUID) -> RoadmapVersion | None:
        self._task(task_id)
        roadmaps = self._roadmaps.get(task_id, {})
        return roadmaps[max(roadmaps)] if roadmaps else None

    async def append_user_message(
        self,
        task_id: UUID,
        message: UserMessageRequest,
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
        batch: LearningEventBatchRequest,
    ) -> int:
        self._task(task_id)
        existing_batch = self._event_batches.get(batch.input_id)
        if existing_batch is not None:
            if existing_batch != (task_id, batch):
                raise IdempotencyConflictError(
                    "input_id was reused with a different learning event batch"
                )
            return 0

        accepted_events = {}
        for event in batch.events:
            existing_event = self._events.get(event.event_id)
            if existing_event is not None:
                if existing_event != (task_id, event):
                    raise IdempotencyConflictError(
                        "event_id was reused with different learning event content"
                    )
                continue
            accepted_events[event.event_id] = (task_id, event)
        self._events.update(accepted_events)
        self._event_batches[batch.input_id] = (task_id, batch)
        return len(accepted_events)

    async def append_learner_state(
        self,
        task_id: UUID,
        state: LearnerState,
        evidence: tuple[Evidence, ...],
    ) -> LearnerStateSnapshot:
        self._task(task_id)
        states = self._learner_states.setdefault(task_id, [])
        expected_version = len(states) + 1
        if state.version != expected_version:
            raise VersionConflictError(
                f"expected learner state version {expected_version}, got {state.version}"
            )
        self._validate_evidence_sources(task_id, evidence)
        self._validate_evidence_links(task_id, state, evidence)
        stored = LearnerStateSnapshot(
            record_id=uuid4(),
            task_id=task_id,
            version=state.version,
            summary_markdown=state.summary_markdown,
            competencies=[item.model_dump(mode="json") for item in state.competencies],
            created_at=datetime.now(UTC),
        )
        batch = EvidenceBatch(
            record_id=uuid4(),
            task_id=task_id,
            learner_state_id=stored.record_id,
            evidence=[item.model_dump(mode="json") for item in evidence],
            created_at=stored.created_at,
        )
        states.append(stored)
        self._evidence_batches[stored.record_id] = batch
        return stored

    async def append_roadmap_version(
        self,
        task_id: UUID,
        roadmap: Roadmap,
    ) -> RoadmapVersion:
        self._task(task_id)
        roadmaps = self._roadmaps.setdefault(task_id, {})
        expected_version = len(roadmaps) + 1
        if roadmap.version != expected_version:
            raise VersionConflictError(
                f"expected roadmap version {expected_version}, got {roadmap.version}"
            )
        stored = RoadmapVersion(
            record_id=uuid4(),
            task_id=task_id,
            version=roadmap.version,
            learning_goal=roadmap.learning_goal,
            nodes=[item.model_dump(mode="json") for item in roadmap.nodes],
            created_at=datetime.now(UTC),
        )
        roadmaps[roadmap.version] = stored
        return stored

    async def get_roadmap_version(
        self,
        task_id: UUID,
        version: int,
    ) -> RoadmapVersion:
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
        task.active_run_id = run_id
        task.status = TaskStatus.RUNNING
        task.version += 1
        task.updated_at = datetime.now(UTC)
        return self._copy_task(task)

    async def finish_run(
        self,
        task_id: UUID,
        run_id: UUID,
        status: TaskStatus,
    ) -> LearningTask:
        task = self._task(task_id)
        if task.active_run_id != run_id:
            raise ActiveRunConflictError(f"run {run_id} does not own task {task_id}")
        task.active_run_id = None
        task.status = status
        task.version += 1
        task.updated_at = datetime.now(UTC)
        return self._copy_task(task)

    @staticmethod
    def _copy_task(task: LearningTask) -> LearningTask:
        return LearningTask(
            **{column.key: getattr(task, column.key) for column in LearningTask.__table__.columns}
        )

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
                        for input_id in self._create_requests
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
            str(item["evidence_id"])
            for batch in self._evidence_batches.values()
            if batch.task_id == task_id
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
