"""主 Agent 的持久提问控制工具；不访问沙箱。"""

from typing import Annotated

from langchain_core.tools import BaseTool
from langchain_core.tools.base import ArgsSchema
from langgraph.types import interrupt
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from chapterflow.errors import UserFacingError


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Option(InputModel):
    label: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=240)

    @field_validator("label", "description")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Must not be blank")
        return value


class Question(InputModel):
    id: str = Field(max_length=64, pattern=r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
    header: str = Field(min_length=1, max_length=12)
    question: str = Field(min_length=1, max_length=600)
    options: list[Option] = Field(default_factory=list, max_length=3)

    @field_validator("header", "question")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Must not be blank")
        return value

    @model_validator(mode="after")
    def check_options(self):
        labels = [o.label.strip() for o in self.options]
        if len(labels) == 1 or len(set(labels)) != len(labels):
            raise ValueError("Use zero or 2–3 distinct options")
        return self


class AskUserInput(InputModel):
    questions: list[Question] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def distinct_ids(self):
        if len({q.id for q in self.questions}) != len(self.questions):
            raise ValueError("Question ids must be unique")
        return self


class Answer(InputModel):
    answers: list[Annotated[str, StringConstraints(min_length=1, max_length=4000)]] = Field(min_length=1, max_length=1)

    @field_validator("answers")
    @classmethod
    def nonblank(cls, value):
        if not value[0].strip():
            raise ValueError("Answer must not be blank")
        return value


class AnswerInput(InputModel):
    answers: dict[str, Answer] = Field(min_length=1, max_length=3)


class UserInputError(UserFacingError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class UserInputRequired(Exception):
    """内部控制信号：本次执行已退出，任务持久等待用户回答。"""

    def __init__(self, question):
        self.question = question
        super().__init__("Waiting for user input")


class AskUserTool(BaseTool):
    name: str = "ask_user"
    description: str = (
        "Ask the user 1–3 focused questions ONLY when a missing decision materially affects the result. "
        "Prefer one question, optionally with 2–3 options (recommended first). The client always allows free text. "
        "MUST call alone, after collecting all subagent results. Execution pauses durably until the user submits."
    )
    args_schema: ArgsSchema | None = AskUserInput

    def _run(self, *args, **kwargs):
        raise NotImplementedError("Use ask_user through the dedicated graph node")

    async def _arun(self, *args, **kwargs):
        raise NotImplementedError("Use ask_user through the dedicated graph node")

    @staticmethod
    def pause(arguments, tool_call_id):
        normalized = AskUserInput.model_validate(arguments).model_dump()["questions"]
        return interrupt({"kind": "ask_user", "tool_call_id": tool_call_id, "questions": normalized})
