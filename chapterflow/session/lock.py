"""单会话执行锁：CLI 用 PostgreSQL advisory lock，隔离测试用进程内锁。"""

import asyncio
import hashlib
from contextlib import asynccontextmanager

import psycopg

from chapterflow.errors import UserFacingError


class SessionGuard:
    def __init__(self, dsn: str | None = None):
        self._dsn = dsn
        self._locks = {}

    @asynccontextmanager
    async def hold(self, session_key: str):
        if self._dsn:
            value = int.from_bytes(
                hashlib.sha256(("chapterflow:thread:" + session_key).encode()).digest()[:8],
                "big",
                signed=True,
            )
            async with await psycopg.AsyncConnection.connect(
                self._dsn, autocommit=True
            ) as connection:
                async with connection.cursor() as cursor:
                    await cursor.execute("SELECT pg_try_advisory_lock(%s)", (value,))
                    row = await cursor.fetchone()
                    acquired = row is not None and row[0]
                if not acquired:
                    raise UserFacingError("This session is already running in another process")
                try:
                    yield
                finally:
                    async with connection.cursor() as cursor:
                        await cursor.execute("SELECT pg_advisory_unlock(%s)", (value,))
        else:
            lock = self._locks.setdefault(session_key, asyncio.Lock())
            if lock.locked():
                raise UserFacingError("This session is already running")
            async with lock:
                yield
