"""Shared task control and bounded progress replay for agent and research runs."""

import asyncio
from collections import deque

from chapterflow.runtime.events import AgentEvent, TurnStatus


class ProgressRun:
    def __init__(self, started: AgentEvent, history_limit: int):
        self.id = started.turn_id
        self.session_key = started.session_key
        self.status: TurnStatus = "running"
        self._task: asyncio.Task
        self._started = started
        self.dropped_progress = 0
        self.todos: list[dict[str, str]] | None = None
        self._history: deque[AgentEvent] = deque(maxlen=history_limit)
        self._changed = asyncio.Event()
        self._seq = 1
        self._cancel_requested = False
        self._entered = asyncio.Event()

    def retained_events(self):
        return [self._started, *self._history]

    @property
    def done(self):
        return self._task.done()

    def _record_progress(
        self,
        kind,
        *,
        text="",
        tool_name="",
        tool_call_id="",
        parent_call_id="",
        stage="",
        actor="",
        status=None,
        question=None,
        detail="",
        success=None,
        todos=None,
    ):
        """直接作为 on_progress 传给 Agent；写入历史并唤醒所有订阅者。"""
        if self.status != "running" and kind != "turn_finished":
            return
        if len(text) > 2000:
            text = text[:1970] + "\n[progress truncated]"
        if kind == "todo/write":
            self.todos = todos
        event = AgentEvent(
            turn_id=self.id,
            session_key=self.session_key,
            seq=self._seq,
            kind=kind,
            text=text,
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            parent_call_id=parent_call_id[:128],
            stage=stage[:64],
            actor=actor[:80],
            status=status,
            question=question,
            detail=detail[:500],
            success=success,
            todos=todos,
        )
        self._seq += 1
        if len(self._history) == self._history.maxlen:
            self.dropped_progress += 1
        self._history.append(event)
        self._changed.set()

    async def events(self, after=-1):
        """各订阅者持有自己的游标；读取历史不会取走其他订阅者的事件。"""
        while True:
            # 清除通知后再读历史；从读取到开始等待之间没有 await，不会漏掉新事件。
            self._changed.clear()
            # Copy only unseen events before yielding. Producers may mutate the deque.
            batch = []
            for event in reversed(self._history):
                if event.seq <= after:
                    break
                batch.append(event)
            if after < self._started.seq:
                batch.append(self._started)
            for event in reversed(batch):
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
