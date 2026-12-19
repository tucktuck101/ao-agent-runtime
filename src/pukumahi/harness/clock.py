"""The clock interface: all time in the Agent comes from here so tests can control it."""

from __future__ import annotations

import asyncio
import contextlib
import heapq
import itertools
from datetime import UTC, datetime, timedelta
from typing import Protocol, runtime_checkable


class Clock(Protocol):
    def now(self) -> datetime:
        """The current time, timezone-aware."""
        ...

    async def sleep(self, seconds: float) -> None: ...


@runtime_checkable
class CanAdvance(Protocol):
    """A Clock whose time can be moved forward (`ManualClock`, `FastForwardClock`). The client
    API offers `POST /clock/advance` only for an Agent whose clock is one."""

    async def advance(self, seconds: float) -> None: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class FastForwardClock:
    """The system clock that can also jump ahead: time passes as usual, and `advance(s)` moves
    it `s` seconds further on at once, waking every sleeper that is then due. What the Agent
    runs on when started with `PUKUMAHI_FAST_FORWARD=1` (fake provider only, see `Settings`), so
    scenarios on a real container need not wait for cron firings or retry backoff. The jumps
    are in memory: a restarted Agent is back on the real time."""

    def __init__(self) -> None:
        self._ahead = timedelta()
        self._advanced = asyncio.Event()

    def now(self) -> datetime:
        return datetime.now(UTC) + self._ahead

    async def sleep(self, seconds: float) -> None:
        deadline = self.now() + timedelta(seconds=seconds)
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

    async def sleep(self, seconds: float) -> None:
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        heapq.heappush(
            self._sleepers, (self._now + timedelta(seconds=seconds), next(self._ids), future)
        )
        await future

    async def advance(self, seconds: float) -> None:
        """Move time forward, wake every sleeper that is now due, and let them run."""
        self._now += timedelta(seconds=seconds)
        while self._sleepers and self._sleepers[0][0] <= self._now:
            _, _, future = heapq.heappop(self._sleepers)
            if not future.done():
                future.set_result(None)
        await asyncio.sleep(0)
