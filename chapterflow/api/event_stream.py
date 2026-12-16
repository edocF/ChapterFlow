"""把 Turn 事件转换为 SSE；连接断开只结束订阅。"""

import asyncio
import json
from contextlib import suppress
from dataclasses import asdict

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from chapterflow.runtime.progress import ProgressRun


def _frame(kind, data, sequence=None):
    prefix = f"id: {sequence}\n" if sequence is not None else ""
    return prefix + f"event: {kind}\ndata: " + json.dumps(data, ensure_ascii=False) + "\n\n"


async def stream_events(turn: ProgressRun, after=-1, *, heartbeat_seconds=15):
    yield ": connected\n\n"
    events = turn.events(after=after)
    # 每个连接只预读一条事件，心跳超时不取消这个等待，更不会取消 Turn。
    pending = asyncio.create_task(anext(events, None))
    try:
        while True:
            ready, _ = await asyncio.wait([pending], timeout=heartbeat_seconds)
            if not ready:
                yield ": keep-alive\n\n"
                continue
            event = pending.result()
            if event is None:
                return
            if event.seq > after + 1:
                yield _frame(
                    "stream_gap",
                    {
                        "after": after,
                        "next_seq": event.seq,
                        "message": "Some older progress events are no longer retained.",
                    },
                )
            yield _frame(event.kind, asdict(event), event.seq)
            after = event.seq
            pending = asyncio.create_task(anext(events, None))
    finally:
        pending.cancel()
        with suppress(asyncio.CancelledError):
            await pending
        await events.aclose()


def event_response(request: Request, turn: ProgressRun, after: int):
    if after == -1 and "last-event-id" in request.headers:
        try:
            after = int(request.headers["last-event-id"])
            if after < 0:
                raise ValueError
        except ValueError:
            raise HTTPException(422, "Last-Event-ID must be a nonnegative integer") from None
    return StreamingResponse(
        stream_events(turn, after),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
