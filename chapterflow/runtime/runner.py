"""每个 Runtime 同时运行一轮；控制调用与工作任务独立。"""

import asyncio
import uuid
from typing import Any

from chapterflow.agent.tools.ask_user import UserInputRequired
from chapterflow.errors import UserFacingError, UserFacingValueError
from chapterflow.runtime.events import AgentEvent
from chapterflow.runtime.progress import ProgressRun


class Turn(ProgressRun):
    """一轮执行及其结果、事件历史；CLI 和 HTTP 可以分别订阅。"""

    def __init__(self, agent: Any, content: str | None, session_key: str, *, resume=False, required_output=None, input_metadata=None):
        super().__init__(AgentEvent(uuid.uuid4().hex, session_key, 0, "turn_started"), 256)
        self.result: str | None = None
        self.error: str | None = None
        self._task = asyncio.create_task(
            self._run(agent, content, resume, required_output, input_metadata), name=f"agent-turn:{self.id}"
        )

    async def _run(self, agent, content, resume, required_output, input_metadata):
        self._entered.set()
        try:
            if resume:
                self.result = await agent.resume_direct(
                    self.session_key,
                    on_progress=self._record_progress,
                )
            else:
                options = {"required_output": required_output} if required_output is not None else {}
                if input_metadata is not None:
                    options["input_metadata"] = input_metadata
                self.result = await agent.process_direct(
                    content,
                    self.session_key,
                    on_progress=self._record_progress,
                    **options,
                )
            self.status = "completed"
        except UserInputRequired as waiting:
            self._record_progress("user_input_requested", question=waiting.question)
            self.status = "waiting"
        except asyncio.CancelledError:
            # 工作协程的 finally 和 Agent 的 checkpoint 收尾已经完成。
            self.status = "cancelled"
        except Exception as error:
            self.status = "failed"
            self.error = (
                str(error)
                if isinstance(error, (UserFacingError, UserFacingValueError))
                else (
                    f"Turn failed ({type(error).__name__}); inspect checkpoint-state. Unfinished turns require --resume."
                )
            )
        finally:
            self._record_progress("turn_finished", status=self.status, text=self.error or "")
        return self.result


class AgentRuntime:
    def __init__(self, agent):
        self.agent = agent
        self.active_turn = None
        self._closed = False

    def start(self, content, session_key, *, resume=False, required_output=None, input_metadata=None):
        if self._closed:
            raise RuntimeError("Runtime is closed")
        if self.active_turn is not None and not self.active_turn.done:
            raise RuntimeError("A turn is already running; cancel it before starting another")
        if not session_key or len(session_key) > 255:
            raise ValueError("session_key must contain 1 to 255 characters")
        if resume and content is not None:
            raise ValueError("Resume does not accept new input")
        if resume and required_output is not None:
            raise ValueError("Resume preserves the original required output")
        if resume and input_metadata is not None:
            raise ValueError("Resume preserves the original request metadata")
        if not resume and (not isinstance(content, str) or not content.strip()):
            raise ValueError("Message must not be empty")
        self.active_turn = Turn(self.agent, content, session_key, resume=resume, required_output=required_output, input_metadata=input_metadata)
        return self.active_turn

    async def cancel(self, turn_id):
        turn = self.active_turn
        if turn is None or turn.id != turn_id:
            return False
        return await turn.cancel()

    async def close(self):
        self._closed = True
        if self.active_turn is not None:
            await self.active_turn.cancel()
