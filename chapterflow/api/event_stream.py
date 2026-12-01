"""把 Turn 事件转换为 SSE；连接断开只结束订阅。"""

import asyncio
import json
from contextlib import suppress
from dataclasses import asdict

from chapterflow.runtime.runner import Turn


def _frame(kind, data, sequence=None):
    prefix = f"id: {sequence}\n" if sequence is not None else ""
    return prefix + f"event: {kind}\ndata: " + json.dumps(data, ensure_ascii=False) + "\n\n"


async def stream_events(turn: Turn, after=-1, *, heartbeat_seconds=15):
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
