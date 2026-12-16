"""进程内、跨 Guard 实例的单会话保护；不承诺多进程协作。"""

from contextlib import asynccontextmanager
from threading import Lock

from chapterflow.errors import UserFacingError

_MUTEX = Lock()
_ACTIVE: set[str] = set()


class SessionGuard:
    @asynccontextmanager
    async def hold(self, session_key: str):
        with _MUTEX:
            if session_key in _ACTIVE:
                raise UserFacingError("This session is already running")
            _ACTIVE.add(session_key)
        try:
            yield
        finally:
            with _MUTEX:
                _ACTIVE.remove(session_key)
