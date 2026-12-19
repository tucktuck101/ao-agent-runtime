"""The clock interface: all time in the Agent comes from here so tests can control it."""

from __future__ import annotations

import asyncio
import contextlib
import heapq
import itertools
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from typing import Protocol, runtime_checkable


class Clock(Protocol):
    def now(self) -> datetime:
        """The current time, timezone-aware."""
        ...

    def sleep(self, seconds: float) -> Awaitable[None]:
        """Wait `seconds` from the moment of this call, not from when the wait is first awaited
        or scheduled: a clock moved in between still counts."""
        ...


@runtime_checkable
class CanAdvance(Clock, Protocol):
    """A Clock whose time can be moved forward (`ManualClock`, `FastForwardClock`)."""

    async def advance(self, seconds: float) -> None: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def sleep(self, seconds: float) -> Awaitable[None]:
        return asyncio.sleep(seconds)


class FastForwardClock:
    """The system clock that can also jump ahead: time passes as usual, and `advance(s)` moves
    it `s` seconds further on at once, waking every sleeper that is then due. For scenarios that
    must not wait for cron firings or retry backoff. The jumps are in memory: a new instance
    is back on the real time."""

    def __init__(self) -> None:
        self._ahead = timedelta()
        self._advanced = asyncio.Event()

    def now(self) -> datetime:
        return datetime.now(UTC) + self._ahead

    def sleep(self, seconds: float) -> Awaitable[None]:
        return self._sleep_until(self.now() + timedelta(seconds=seconds))

    async def _sleep_until(self, deadline: datetime) -> None:
        while (remaining := (deadline - self.now()).total_seconds()) > 0:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._advanced.wait(), remaining)

    async def advance(self, seconds: float) -> None:
        self._ahead += timedelta(seconds=seconds)
        woken, self._advanced = self._advanced, asyncio.Event()
        woken.set()
        await asyncio.sleep(0)


class ManualClock:
    """A clock that only moves when `advance` is called. For tests."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
        self._sleepers: list[tuple[datetime, int, asyncio.Future[None]]] = []
        self._ids = itertools.count()

    def now(self) -> datetime:
        return self._now

    def sleep(self, seconds: float) -> Awaitable[None]:
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        heapq.heappush(
            self._sleepers, (self._now + timedelta(seconds=seconds), next(self._ids), future)
        )
        return future

    async def advance(self, seconds: float) -> None:
        """Move time forward, wake every sleeper that is now due, and let them run."""
        self._now += timedelta(seconds=seconds)
        while self._sleepers and self._sleepers[0][0] <= self._now:
            _, _, future = heapq.heappop(self._sleepers)
            if not future.done():
                future.set_result(None)
        await asyncio.sleep(0)
