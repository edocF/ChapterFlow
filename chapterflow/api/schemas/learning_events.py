from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

InteractionLearningEventType = Literal[
    "answer_submitted",
    "hint_opened",
    "retry_started",
    "confidence_submitted",
]
ChapterLearningEventType = Literal[
    "chapter_feedback_submitted",
    "chapter_completed",
]


class InteractionLearningEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1, max_length=128)
    occurred_at: datetime
    type: InteractionLearningEventType
    chapter_id: str = Field(min_length=1, max_length=128)
    chapter_version: int = Field(ge=1, le=2**63 - 1)
    interaction_id: str = Field(min_length=1, max_length=128)
    attempt: int = Field(ge=1)
    payload: dict[str, Any]


class ChapterLearningEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1, max_length=128)
    occurred_at: datetime
    type: ChapterLearningEventType
    chapter_id: str = Field(min_length=1, max_length=128)
    chapter_version: int = Field(ge=1, le=2**63 - 1)
    payload: dict[str, Any]


LearningEvent = Annotated[
    InteractionLearningEvent | ChapterLearningEvent,
    Field(discriminator="type"),
]


class LearningEventBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_id: UUID
    events: list[LearningEvent] = Field(min_length=1, max_length=100)
