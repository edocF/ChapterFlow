"""HTTP 输入输出；不返回运行时对象、连接配置或原始异常。"""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from chapterflow.runtime.events import TurnStatus
from chapterflow.runtime.runner import Turn


class StartTurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    session_key: str = Field(min_length=1, max_length=255, examples=["api:my-project"])
    message: str | None = Field(default=None, max_length=64_000)
    resume: bool = False

    @model_validator(mode="after")
    def check_input(self) -> Self:
        if not self.session_key.strip():
            raise ValueError("session_key must not be blank")
        if self.resume and self.message is not None:
            raise ValueError("resume does not accept message")
        if not self.resume and (self.message is None or not self.message.strip()):
            raise ValueError("message is required for a new turn")
        return self


class TurnView(BaseModel):
    turn_id: str
    session_key: str
    status: TurnStatus
    result: str | None = None
    error: str | None = None
    dropped_progress: int = 0

    @classmethod
    def from_turn(cls, turn: Turn) -> Self:
        return cls(
            turn_id=turn.id,
            session_key=turn.session_key,
            status=turn.status,
            result=turn.result,
            error=turn.error,
            dropped_progress=turn.dropped_progress,
        )


class StartedTurn(BaseModel):
    turn_id: str
    session_key: str
    status: TurnStatus
    events_url: str
    result_url: str
    cancel_url: str


class CancelledTurn(BaseModel):
    cancelled: bool
    turn: TurnView
