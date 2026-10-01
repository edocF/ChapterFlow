from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class StartLearningTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    input_id: UUID
    topic: str = Field(min_length=1, max_length=200)
    learning_goal: str = Field(min_length=1, max_length=2000)
    learner_message: str | None = Field(default=None, min_length=1, max_length=4000)


class UserMessageInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message_id: str = Field(min_length=1, max_length=128)
    reply_to_message_id: str | None = Field(default=None, min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=12000)
