"""书本的三个写入请求；执行与事件响应沿用已有格式。"""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from chapterflow.agent.tools.ask_user import AnswerInput as AnswerInput
from chapterflow.api.schemas.turns import check_turn_input


class CreateBookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(default="", max_length=64_000)

    @field_validator("title")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Must not be blank")
        return value


class LearningFeedbackReference(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    chapter_id: str = Field(min_length=1, max_length=128)
    chapter_version: int = Field(ge=1, le=2**63 - 1)
    through_seq: int = Field(ge=0, le=2**63 - 1)


class BookTurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    message: str | None = Field(default=None, max_length=64_000)
    resume: bool = False
    required_output: Literal["book"] | None = None
    resume_question_id: str | None = Field(default=None, min_length=1, max_length=128)
    learning_feedback: LearningFeedbackReference | None = None
    chapter_action: Literal["append_one"] | None = None
    expected_book_revision: int | None = Field(default=None, ge=0, strict=True)

    @model_validator(mode="after")
    def check_input(self) -> Self:
        check_turn_input(self.message, self.resume, self.model_fields_set)
        if self.resume_question_id is not None and not self.resume:
            raise ValueError("resume_question_id requires resume")
        if self.resume and {"learning_feedback", "chapter_action", "expected_book_revision"} & self.model_fields_set:
            raise ValueError("resume preserves original feedback and chapter action")
        if self.chapter_action == "append_one":
            if self.required_output != "book" or self.learning_feedback is None or self.expected_book_revision is None:
                raise ValueError("append_one requires book output, revision and feedback reference")
        elif self.expected_book_revision is not None:
            raise ValueError("expected_book_revision requires append_one")
        return self


class UpdateGoalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    content: str = Field(min_length=1, max_length=64_000)
    expected_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    cancel_active: bool = False

    @field_validator("content")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Must not be blank")
        return value
