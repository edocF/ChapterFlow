"""本地 SQLite checkpoint 生命周期与异步入口。"""

import asyncio
import sys
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver


def _windows_loop() -> asyncio.AbstractEventLoop:
    loop = asyncio.SelectorEventLoop()
    asyncio.set_event_loop(loop)
    return loop


def run_async[T](coro: Coroutine[Any, Any, T]) -> T:
    """在独立 Runner 中完成异步资源生命周期；Windows 使用 SelectorEventLoop。"""
    windows = sys.platform == "win32"
    try:
        with asyncio.Runner(loop_factory=_windows_loop if windows else None) as runner:
            return runner.run(coro)
    finally:
        if windows:
            asyncio.set_event_loop(None)


@asynccontextmanager
async def open_checkpointer(path: Path) -> AsyncIterator[AsyncSqliteSaver]:
    """在同一个 async with 中创建、使用并关闭 saver。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(path)) as checkpointer:
        await checkpointer.setup()
        yield checkpointer


async def setup_checkpoints(path: Path) -> None:
    """创建或迁移框架表，不调用模型。"""
    async with open_checkpointer(path):
        pass
