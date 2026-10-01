from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from chapterflow.contracts.learning_event import LearningEventBatchInput
from chapterflow.contracts.transport import UserMessageInput
from chapterflow.learning_model.models import Evidence, LearnerState, Roadmap


class RepositoryError(RuntimeError):
    """Base error returned by the product persistence seam."""


class TaskNotFoundError(RepositoryError):
    pass


class IdempotencyConflictError(RepositoryError):
    pass


class VersionConflictError(RepositoryError):
    pass


class ActiveRunConflictError(RepositoryError):
    pass


class UnknownEvidenceSourceError(RepositoryError):
    pass


class UnknownEvidenceError(RepositoryError):
    pass


class TaskStatus(StrEnum):
    CREATED = "created"
    RUNNING = "running"
    WAITING = "waiting"
    PLANNING_READY = "planning_ready"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


class RepositoryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class CreateLearningTask(RepositoryModel):
    task_id: UUID
    input_id: UUID
    topic: str = Field(min_length=1, max_length=200)
    learning_goal: str = Field(min_length=1, max_length=2000)
    learner_message: str | None = Field(default=None, min_length=1, max_length=4000)


class LearningTask(RepositoryModel):
    task_id: UUID
    topic: str
    learning_goal: str
    status: TaskStatus
    version: int = Field(ge=1)
    active_run_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class CreateTaskResult(RepositoryModel):
    task: LearningTask
    created: bool


class StoredLearnerState(RepositoryModel):
    record_id: UUID
    task_id: UUID
    state: LearnerState
    evidence: tuple[Evidence, ...]
    created_at: datetime


class StoredRoadmapVersion(RepositoryModel):
    record_id: UUID
    task_id: UUID
    roadmap: Roadmap
    created_at: datetime


class TaskContext(RepositoryModel):
    task: LearningTask
    latest_learner_state: StoredLearnerState | None = None
    latest_roadmap: StoredRoadmapVersion | None = None


class ProductRepository(Protocol):
    async def create_task(self, command: CreateLearningTask) -> CreateTaskResult: ...

    async def get_task_context(self, task_id: UUID) -> TaskContext: ...

    async def append_user_message(
        self,
        task_id: UUID,
        message: UserMessageInput,
    ) -> bool: ...

    async def append_learning_events(
        self,
        task_id: UUID,
        batch: LearningEventBatchInput,
    ) -> int: ...

    async def append_learner_state(
        self,
        task_id: UUID,
        state: LearnerState,
        evidence: tuple[Evidence, ...],
    ) -> StoredLearnerState: ...

    async def append_roadmap_version(
        self,
        task_id: UUID,
        roadmap: Roadmap,
    ) -> StoredRoadmapVersion: ...

    async def get_roadmap_version(
        self,
        task_id: UUID,
        version: int,
    ) -> StoredRoadmapVersion: ...

    async def claim_run(
        self,
        task_id: UUID,
        run_id: UUID,
        expected_version: int,
    ) -> LearningTask: ...

    async def finish_run(
        self,
        task_id: UUID,
        run_id: UUID,
        status: TaskStatus,
    ) -> LearningTask: ...

