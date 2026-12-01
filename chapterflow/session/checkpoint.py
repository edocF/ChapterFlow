"""PostgreSQL checkpoint 资源管理：初始化表、打开连接，以及兼容 Windows 的异步入口。"""

import asyncio
import sys
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager
from typing import Any

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from chapterflow.config.schema import Config


def require_postgres_dsn(config: Config) -> str:
    """读取必需的连接配置，错误消息不包含凭据。"""
    dsn = config.checkpoint.postgres_dsn.get_secret_value()
    if not dsn:
        raise ValueError("请设置 CHAPTERFLOW_CHECKPOINT__POSTGRES_DSN，再运行 checkpoint-setup。")
    return dsn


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
async def open_checkpointer(dsn: str) -> AsyncIterator[AsyncPostgresSaver]:
    """在同一个 async with 中创建、使用并关闭 saver。"""
    async with AsyncPostgresSaver.from_conn_string(dsn) as checkpointer:
        yield checkpointer


async def setup_checkpoints(dsn: str) -> None:
    """创建或迁移框架表，不调用模型。"""
    async with open_checkpointer(dsn) as checkpointer:
        await checkpointer.setup()
