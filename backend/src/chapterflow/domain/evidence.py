from enum import StrEnum

from pydantic import Field

from chapterflow.domain.base import DomainModel


class EvidenceKind(StrEnum):
    CONVERSATION_RESPONSE = "conversation_response"
    CHAPTER_INTERACTION = "chapter_interaction"
    CHAPTER_FEEDBACK = "chapter_feedback"


class EvidenceSourceKind(StrEnum):
    TASK_INTAKE = "task_intake"
    USER_MESSAGE = "user_message"
    LEARNING_EVENT = "learning_event"


class EvidenceSource(DomainModel):
    kind: EvidenceSourceKind
    source_id: str = Field(min_length=1, max_length=128)


class Evidence(DomainModel):
    evidence_id: str = Field(min_length=1, max_length=128)
    kind: EvidenceKind
    summary: str = Field(min_length=1, max_length=2000)
    sources: tuple[EvidenceSource, ...] = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)
    needs_review: bool = False
