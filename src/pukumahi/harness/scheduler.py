"""The Scheduler: owns Tasks. It stores them, decides when each is due, and starts a Run
(a new Thread plus a `run` item of Work in) every time one fires.

Time comes only from the clock. Due-ness is a pure function of the stored `next_due_at` and
`clock.now()`, so `tick()` is deterministic and tests drive it by advancing a `ManualClock`.
Firing a Task and moving its `next_due_at` on are one storage transaction, so a restart can
neither lose nor repeat a firing. A Task that fell due while the Agent was down fires once
when it comes back and is then rescheduled from the current time (missed firings coalesce).

A Task set to `ask_before_run` still fires on schedule, but the Run waits in its Thread for the
person's Approval (the Agent starts it once approved). A Run of any Task may also park on an
Approval for a Tool call. Whether a firing drops the Approvals its Task's earlier Runs are
still waiting on (the default: the new Run takes their place), or is skipped because the Task
keeps them (`skip_if_pending`), is decided inside `Storage.fire_task`, in the same transaction,
so every path that starts a Run (including a Watch's) obeys it.

Each kind of Task is a `TriggerKind`: how its first and next due times are worked out. A Watch
is due every `interval` seconds, but being due only means "look": it fires (starts a Run) when
what it observes differs from the previous poll. Its first poll is a baseline and never fires.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from cronsim import CronSim, CronSimError

from pukumahi.data.storage import Firing, Storage, Task, TaskKind
from pukumahi.harness.clock import Clock
from pukumahi.harness.watches import FolderObserver, Observer, UrlObserver, WatchError

log = logging.getLogger(__name__)

# How long the scheduler sleeps at most; a ceiling so a wall clock that jumped (the Mac slept)
# is noticed. Creating or cancelling a Task wakes it at once.
MAX_SLEEP = 30.0
# The shortest time between two polls of a Watch (seconds).
MIN_INTERVAL = 1


# Added to the Thread of an Approval a newer firing of the same Task replaced.
REPLACED_NOTE = (
    "This approval was dropped: the task fired again before it was answered, so this run "
    "ends here and does not go on. A new run takes its place."
)


class TaskError(Exception):
    """The request for a Task is invalid; the message says why and is shown to the person."""


class TriggerKind(Protocol):
    """When a kind of Task is due. `trigger` is the Task's stored settings (with its `tz`)."""

    def first_due(self, trigger: dict[str, Any], now: datetime) -> datetime:
        """When a new Task is first due. Raises `TaskError` if the settings are no good."""
        ...

    def next_due(self, trigger: dict[str, Any], now: datetime) -> datetime | None:
        """When it is due after firing at `now`; None when it has nothing left to do."""
        ...


class ScheduleKind:
    """Recurring: a five-field cron expression, read in the Task's time zone."""

    def first_due(self, trigger: dict[str, Any], now: datetime) -> datetime:
        return self._next(trigger, now)

    def next_due(self, trigger: dict[str, Any], now: datetime) -> datetime | None:
        return self._next(trigger, now)

    def upcoming(self, trigger: dict[str, Any], now: datetime, count: int) -> list[datetime]:
        """The next `count` firing times after `now`."""
        times: list[datetime] = []
        for _ in range(count):
            now = self._next(trigger, now)
            times.append(now)
        return times

    @staticmethod
    def _next(trigger: dict[str, Any], after: datetime) -> datetime:
        cron = trigger["cron"]
        local = after.astimezone(ZoneInfo(trigger["tz"]))
        try:
            due = next(CronSim(cron, local), None)
        except CronSimError as exc:
            raise TaskError(f"invalid cron expression {cron!r}: {exc}") from exc
        if due is None:
            raise TaskError(f"cron expression {cron!r} never fires")
        return due.astimezone(UTC)


class TimerKind:
    """Once: due at the instant stored in `trigger["at"]` (ISO, UTC)."""

    def first_due(self, trigger: dict[str, Any], now: datetime) -> datetime:
        due = datetime.fromisoformat(trigger["at"])
        if due <= now:
            raise TaskError("that time is not in the future")
        return due

    def next_due(self, trigger: dict[str, Any], now: datetime) -> datetime | None:
        return None


class WatchKind:
    """Polled: due every `trigger["interval"]` seconds, for as long as it is active."""

    def first_due(self, trigger: dict[str, Any], now: datetime) -> datetime:
        return self._after(trigger, now)

    def next_due(self, trigger: dict[str, Any], now: datetime) -> datetime | None:
        return self._after(trigger, now)

    @staticmethod
    def _after(trigger: dict[str, Any], now: datetime) -> datetime:
        return now + timedelta(seconds=trigger["interval"])


class Scheduler:
    """Usage: create/list/cancel Tasks; `start()` runs the loop that fires them, `stop()` ends it.

    `on_fired` is called after each firing is stored (the Agent wakes its worker and tells the
    clients). `timezone` is the local zone new Tasks are created in. Watches on folders are
    confined to `workspace`.
    """

    def __init__(
        self,
        storage: Storage,
        clock: Clock,
        timezone: tzinfo,
        on_fired: Callable[[Firing], Awaitable[None]],
        workspace: Path,
    ) -> None:
        self._storage = storage
        self._clock = clock
        self._zone = timezone
        self._on_fired = on_fired
        self.kinds: dict[TaskKind, TriggerKind] = {
            "schedule": ScheduleKind(),
            "timer": TimerKind(),
            "watch": WatchKind(),
        }
        self._folders = FolderObserver(workspace)
        self._urls = UrlObserver()
        self._ticking = asyncio.Lock()  # one tick at a time: a Watch is never polled twice
        self._changed = asyncio.Event()
        self._loop: asyncio.Task[None] | None = None

    # Lifecycle

    def start(self) -> None:
        self._loop = asyncio.create_task(self._run(), name="scheduler")

    async def stop(self) -> None:
        if self._loop is not None:
            self._loop.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._loop
            self._loop = None

    # Tasks

    @property
    def zone_name(self) -> str:
        return str(self._zone)

    def now_local(self) -> datetime:
        return self._clock.now().astimezone(self._zone)

    async def create_schedule(
        self, cron: str, prompt: str, *, ask_before_run: bool = False, skip_if_pending: bool = False
    ) -> Task:
        """Raises `TaskError`."""
        fields = cron.split()
        if len(fields) != 5:
            raise TaskError(
                f"a cron expression has 5 fields (minute hour day-of-month month weekday), "
                f"got {len(fields)}: {cron!r}"
            )
        return await self._create(
            "schedule",
            prompt,
            {"cron": " ".join(fields)},
            ask_before_run=ask_before_run,
            skip_if_pending=skip_if_pending,
        )

    async def create_timer(
        self,
        prompt: str,
        *,
        in_seconds: float | None = None,
        at: str | None = None,
        ask_before_run: bool = False,
        skip_if_pending: bool = False,
    ) -> Task:
        """A Timer due `in_seconds` from now, or at `at` (an ISO date and time, in the local
        time zone unless it carries an offset). Exactly one. Raises `TaskError`."""
        if (in_seconds is None) == (at is None):
            raise TaskError("give either in_seconds or at, not both or neither")
        now = self._clock.now()
        if in_seconds is not None:
            if in_seconds <= 0:
                raise TaskError("in_seconds must be positive")
            due = now + timedelta(seconds=in_seconds)
        else:
            assert at is not None
            try:
                parsed = datetime.fromisoformat(at)
            except ValueError:
                raise TaskError(
                    f"not a date and time: {at!r} (use e.g. 2026-01-31T09:30)"
                ) from None
            due = (parsed if parsed.tzinfo else parsed.replace(tzinfo=self._zone)).astimezone(UTC)
        return await self._create(
            "timer",
            prompt,
            {"at": due.isoformat()},
            ask_before_run=ask_before_run,
            skip_if_pending=skip_if_pending,
        )

    async def create_watch(
        self,
        prompt: str,
        interval_seconds: float,
        *,
        folder: str | None = None,
        url: str | None = None,
        ask_before_run: bool = False,
        skip_if_pending: bool = False,
    ) -> Task:
        """A Watch on `folder` (inside the workspace) or on `url`, polled every
        `interval_seconds`. Exactly one of `folder` and `url`. Raises `TaskError`."""
        if (folder is None) == (url is None):
            raise TaskError("give either folder or url, not both or neither")
        if isinstance(interval_seconds, bool) or interval_seconds < MIN_INTERVAL:
            raise TaskError(f"the interval must be at least {MIN_INTERVAL} second")
        trigger: dict[str, Any] = {"interval": interval_seconds}
        try:
            if folder is not None:
                trigger["folder"] = self._folders.check(folder)
            else:
                assert url is not None
                self._urls.check(url)
                trigger["url"] = url
        except WatchError as exc:
            raise TaskError(str(exc)) from exc
        return await self._create(
            "watch",
            prompt,
            trigger,
            ask_before_run=ask_before_run,
            skip_if_pending=skip_if_pending,
        )

    async def list_tasks(self) -> list[Task]:
        return await self._storage.list_tasks()

    async def cancel_task(self, task_id: int) -> Task:
        """Raises `TaskNotFound`, `TaskNotActive`."""
        task = await self._storage.cancel_task(task_id)
        self._changed.set()
        return task

    def upcoming(self, task: Task, count: int) -> list[datetime]:
        """The next firing times of an active Task (a Timer has one)."""
        if task.next_due_at is None:
            return []
        kind = self.kinds[task.kind]
        if isinstance(kind, ScheduleKind):
            return kind.upcoming(task.trigger, self._clock.now(), count)
        return [task.next_due_at]

    async def _create(
        self,
        kind: TaskKind,
        prompt: str,
        trigger: dict[str, Any],
        *,
        ask_before_run: bool,
        skip_if_pending: bool,
    ) -> Task:
        if not prompt.strip():
            raise TaskError("the prompt (what to do each time) is empty")
        trigger = {**trigger, "tz": self.zone_name}
        now = self._clock.now()
        first_due = self.kinds[kind].first_due(trigger, now)
        task = await self._storage.create_task(
            kind,
            prompt.strip(),
            trigger,
            first_due,
            now,
            ask_before_run=ask_before_run,
            skip_if_pending=skip_if_pending,
        )
        self._changed.set()
        return task

    # Firing

    async def tick(self) -> list[Firing]:
        """Fire every Task that is due at the clock's current time."""
        async with self._ticking:
            return await self._tick()

    async def _tick(self) -> list[Firing]:
        now = self._clock.now()
        fired: list[Firing] = []
        watches: list[Task] = []
        for task in await self._storage.due_tasks(now):
            if task.kind == "watch":
                watches.append(task)
                continue
            next_due = self.kinds[task.kind].next_due(task.trigger, now)
            firing = await self._storage.fire_task(task, now, next_due, replace_note=REPLACED_NOTE)
            if firing is not None:
                fired.append(firing)
                await self._on_fired(firing)
        # Polled together: a slow URL must not hold up the others.
        polled = await asyncio.gather(*(self._poll(task, now) for task in watches))
        return fired + [firing for firing in polled if firing is not None]

    async def _poll(self, task: Task, now: datetime) -> Firing | None:
        """Look at what a Watch observes; start a Run only if it differs from the last look."""
        next_due = self.kinds["watch"].next_due(task.trigger, now)
        assert next_due is not None
        observer: Observer = self._folders if "folder" in task.trigger else self._urls
        try:
            seen = await observer.observe(task.trigger, task.state)
        except WatchError as exc:
            log.warning("watch #%s could not be polled: %s", task.id, exc)
            await self._storage.reschedule_task(task, next_due)
            return None
        if not seen.changed:
            await self._storage.reschedule_task(
                task, next_due, seen.state if seen.state != task.state else None
            )
            return None
        firing = await self._storage.fire_task(
            task,
            now,
            next_due,
            state=seen.state,
            prompt=f"{task.prompt}\n\n{seen.detail}",
            replace_note=REPLACED_NOTE,
        )
        if firing is not None:
            await self._on_fired(firing)
        return firing

    async def _run(self) -> None:
        while True:
            self._changed.clear()  # changes from here on are seen by the nap below
            try:
                await self.tick()
                due = await self._storage.next_due_at()
            except Exception:
                log.exception("scheduler tick failed")
                due = None
            wait = MAX_SLEEP
            if due is not None:
                wait = min(MAX_SLEEP, max(0.0, (due - self._clock.now()).total_seconds()))
            await self._nap(wait)

    async def _nap(self, seconds: float) -> None:
        """Wait until `seconds` pass on the clock or a Task is created or cancelled."""
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        sleep = asyncio.ensure_future(self._clock.sleep(seconds))
        changed = asyncio.ensure_future(self._changed.wait())
        # Let the sleep register its deadline before anything else (a test advancing a manual
        # clock) can move the clock: the deadline is then measured from the time computed above.
        await asyncio.sleep(0)
        try:
            await asyncio.wait({sleep, changed}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            sleep.cancel()
            changed.cancel()
