"""独立 DeepSearch HTTP API 的输入输出模型。"""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from chapterflow.research.models import EvidencePack
from chapterflow.runtime.events import TurnStatus


class StartResearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    topic: str = Field(min_length=1, max_length=2000)
    research_on: str | None = Field(default=None, max_length=64)
    max_iterations: int | None = Field(default=None, ge=1, le=12)
    max_concurrent_units: int | None = Field(default=None, ge=1, le=8)
    max_researcher_iterations: int | None = Field(default=None, ge=1, le=12)
    timeout_seconds: float | None = Field(default=None, gt=0, le=900)
    worker_timeout_seconds: float | None = Field(default=None, gt=0, le=600)

    @model_validator(mode="after")
    def validate_fields(self) -> Self:
        cleaned = self.topic.strip()
        if not cleaned:
            raise ValueError("topic must not be blank")
        self.topic = cleaned
        if self.research_on is not None:
            stripped = self.research_on.strip()
            self.research_on = stripped or None
        return self


class ResearchStepView(BaseModel):
    seq: int
    kind: str
    stage: str = ""
    actor: str = ""
    text: str = ""
    detail: str = ""
    success: bool | None = None
    occurred_at: str = ""


def _empty_steps() -> list[ResearchStepView]:
    return []


class ResearchRunView(BaseModel):
    run_id: str
    topic: str
    status: TurnStatus
    duration_seconds: float | None = None
    evidence_pack: EvidencePack | None = None
    events: list[ResearchStepView] = Field(default_factory=_empty_steps)
    error: str | None = None


class StartedResearchRun(BaseModel):
    run_id: str
    topic: str
    status: TurnStatus
    events_url: str
    result_url: str
    cancel_url: str


class CancelledResearchRun(BaseModel):
    cancelled: bool
    run: ResearchRunView
