from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Coroutine, Optional, Set
from zoneinfo import ZoneInfo

from app.core.logging import logger

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
_BACKGROUND_TASKS: Set[asyncio.Task[Any]] = set()


def now_utc() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def now_utc_naive() -> datetime:
    """Return naive UTC datetime without deprecated datetime.utcnow()."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def now_vn() -> datetime:
    """Return timezone-aware Asia/Ho_Chi_Minh timestamp."""
    return datetime.now(VN_TZ)


def spawn_background_task(coro: Coroutine[Any, Any, Any], name: Optional[str] = None) -> asyncio.Task[Any]:
    """Create a background task, keep a strong reference until completion, and log unhandled errors."""
    task = asyncio.create_task(coro, name=name)
    _BACKGROUND_TASKS.add(task)

    def _on_done(t: asyncio.Task[Any]) -> None:
        _BACKGROUND_TASKS.discard(t)
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logger.warning(f"[BG-TASK:{t.get_name()}] Lỗi nền chưa xử lý: {type(exc).__name__}: {exc}")

    task.add_done_callback(_on_done)
    return task


class DynamicConcurrencyGate:
    """
    Async concurrency limiter whose max limit can be updated at runtime
    (replaces static asyncio.Semaphore frozen at import time).
    """

    def __init__(self, limit: int = 5):
        self._limit = max(1, int(limit))
        self._active = 0
        self._cond: Optional[asyncio.Condition] = None

    def _get_cond(self) -> asyncio.Condition:
        if self._cond is None:
            self._cond = asyncio.Condition()
        return self._cond

    @property
    def limit(self) -> int:
        return self._limit

    def set_limit(self, new_limit: int) -> None:
        self._limit = max(1, int(new_limit))
        cond = self._cond
        if cond is not None:
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self._notify_all(cond))
            except RuntimeError:
                pass

    @staticmethod
    async def _notify_all(cond: asyncio.Condition) -> None:
        async with cond:
            cond.notify_all()

    async def __aenter__(self) -> "DynamicConcurrencyGate":
        cond = self._get_cond()
        async with cond:
            await cond.wait_for(lambda: self._active < self._limit)
            self._active += 1
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        cond = self._get_cond()
        async with cond:
            self._active = max(0, self._active - 1)
            cond.notify_all()
