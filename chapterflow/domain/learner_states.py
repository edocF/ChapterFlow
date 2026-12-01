from pydantic import Field, model_validator

from chapterflow.domain.base import DomainModel
from chapterflow.domain.enums import MasteryStatus


class CompetencyState(DomainModel):
    competency_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=200)
    mastery_status: MasteryStatus
    confidence: float = Field(ge=0, le=1)
    evidence_ids: tuple[str, ...] = ()


class LearnerState(DomainModel):
    version: int = Field(ge=1)
    summary_markdown: str = Field(min_length=1, max_length=12000)
    competencies: tuple[CompetencyState, ...] = ()

    @model_validator(mode="after")
    def require_unique_competencies(self) -> "LearnerState":
        competency_ids = [item.competency_id for item in self.competencies]
        if len(competency_ids) != len(set(competency_ids)):
            raise ValueError("competency_id must be unique within a learner state")
        return self
