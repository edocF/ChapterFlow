from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PlanningStatus(StrEnum):
    READY = "ready"
    COMPLETE = "complete"
    FAILED = "failed"


class PlanningError(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    code: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=2000)


class PlanningResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    status: PlanningStatus
    learner_state_id: str | None = Field(default=None, min_length=1, max_length=128)
    roadmap_version_id: str | None = Field(default=None, min_length=1, max_length=128)
    next_chapter_topic: str | None = Field(default=None, min_length=1, max_length=300)
    error: PlanningError | None = None

    @model_validator(mode="after")
    def validate_result_shape(self) -> "PlanningResult":
        if self.status is PlanningStatus.READY:
            if self.learner_state_id is None or self.roadmap_version_id is None:
                raise ValueError("ready requires learner_state_id and roadmap_version_id")
            if self.next_chapter_topic is None:
                raise ValueError("ready requires next_chapter_topic")
            if self.error is not None:
                raise ValueError("ready must not include error")
        elif self.status is PlanningStatus.COMPLETE:
            if self.learner_state_id is None or self.roadmap_version_id is None:
                raise ValueError("complete requires learner_state_id and roadmap_version_id")
            if self.next_chapter_topic is not None:
                raise ValueError("complete must not include next_chapter_topic")
            if self.error is not None:
                raise ValueError("complete must not include error")
        else:
            if self.error is None:
                raise ValueError("failed requires error")
            if self.next_chapter_topic is not None:
                raise ValueError("failed must not include next_chapter_topic")
        return self
