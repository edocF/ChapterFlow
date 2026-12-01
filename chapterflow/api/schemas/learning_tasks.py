from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from chapterflow.domain.enums import TaskStatus


class StartLearningTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    input_id: UUID
    topic: str = Field(min_length=1, max_length=200)
    learning_goal: str = Field(min_length=1, max_length=2000)
    learner_message: str | None = Field(default=None, min_length=1, max_length=4000)


class LearningTaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    task_id: UUID
    topic: str
    learning_goal: str
    status: TaskStatus
    version: int = Field(ge=1)
    created_at: datetime
    updated_at: datetime
