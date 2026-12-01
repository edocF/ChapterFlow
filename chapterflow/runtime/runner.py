"""每个 Runtime 同时运行一轮；控制调用与工作任务独立。"""

import asyncio
import uuid
from collections import deque
from typing import Any

from chapterflow.errors import UserFacingError, UserFacingValueError
from chapterflow.runtime.events import AgentEvent, TurnStatus


class Turn:
    """一轮执行及其结果、事件历史；CLI 和 HTTP 可以分别订阅。"""

    def __init__(self, agent: Any, content: str | None, session_key: str, *, resume=False):
        self.id = uuid.uuid4().hex
        self.session_key = session_key
        self.status: TurnStatus = "running"
        self.result: str | None = None
        self.error: str | None = None
        self.dropped_progress = 0
        self._started = AgentEvent(self.id, session_key, 0, "turn_started")
        self._history: deque[AgentEvent] = deque(maxlen=128)
        self._changed = asyncio.Event()
        self._seq = 1
        self._cancel_requested = False
        self._entered = asyncio.Event()
        self._task = asyncio.create_task(
            self._run(agent, content, resume), name=f"agent-turn:{self.id}"
        )

    @property
    def done(self):
        return self._task.done()

    def _record_progress(self, kind, *, text="", tool_name="", tool_call_id="", status=None):
        """直接作为 on_progress 传给 Agent；写入历史并唤醒所有订阅者。"""
        if self.status != "running" and kind != "turn_finished":
            return
        if len(text) > 2000:
            text = text[:1970] + "\n[progress truncated]"
        event = AgentEvent(
            turn_id=self.id,
            session_key=self.session_key,
            seq=self._seq,
            kind=kind,
            text=text,
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            status=status,
        )
        self._seq += 1
        if len(self._history) == self._history.maxlen:
            self.dropped_progress += 1
        self._history.append(event)
        self._changed.set()

    async def _run(self, agent, content, resume):
        self._entered.set()
        try:
            if resume:
                self.result = await agent.resume_direct(
                    self.session_key,
                    on_progress=self._record_progress,
                )
            else:
                self.result = await agent.process_direct(
                    content,
                    self.session_key,
                    on_progress=self._record_progress,
                )
            self.status = "completed"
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

    async def events(self, after=-1):
        """各订阅者持有自己的游标；读取历史不会取走其他订阅者的事件。"""
        while True:
            # 清除通知后再读历史；从读取到开始等待之间没有 await，不会漏掉新事件。
            self._changed.clear()
            available = [self._started, *self._history]
            batch = [event for event in available if event.seq > after]
            for event in batch:
                yield event
                after = event.seq
            if self.status != "running" and after >= self._seq - 1:
                return
            if not batch:
                await self._changed.wait()

    async def wait(self):
        return await asyncio.shield(self._task)

    async def cancel(self):
        if self.done:
            return False
        # 先让协程进入 try/finally，避免刚 start 就 cancel 时丢失终态。
        await self._entered.wait()
        if self.done:
            return False
        if not self._cancel_requested:
            self._cancel_requested = True
            self._task.cancel()
        await asyncio.shield(self._task)
        return self.status == "cancelled"


class AgentRuntime:
    def __init__(self, agent):
        self.agent = agent
        self.active_turn = None
        self._closed = False

    def start(self, content, session_key, *, resume=False):
        if self._closed:
            raise RuntimeError("Runtime is closed")
        if self.active_turn is not None and not self.active_turn.done:
            raise RuntimeError("A turn is already running; cancel it before starting another")
        if not session_key or len(session_key) > 255:
            raise ValueError("session_key must contain 1 to 255 characters")
        if resume and content is not None:
            raise ValueError("Resume does not accept new input")
        if not resume and (not isinstance(content, str) or not content.strip()):
            raise ValueError("Message must not be empty")
        self.active_turn = Turn(self.agent, content, session_key, resume=resume)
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
