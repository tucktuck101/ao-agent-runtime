"""What each kind of Task is: when it is due, and how it reads to a person.

A kind is a `TriggerKind` over the Task's stored `trigger` settings (JSON, always with the `tz`
name the times are shown in). Everything that differs between Schedules, Timers and Watches
lives here, so the Scheduler and the formatting of Tasks never branch on the kind.

A Watch is due every `interval` seconds, but being due only means "look" (`polled`): the
Scheduler starts a Run when what it observes differs from the previous poll.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

from cronsim import CronSim, CronSimError

from pukumahi.data.storage import TaskKind
from pukumahi.harness.durations import format_duration

# The shortest time between two polls of a Watch (seconds).
MIN_INTERVAL = 1


class TaskError(Exception):
    """The request for a Task is invalid; the message says why and is shown to the person."""


class TriggerKind(Protocol):
    polled: bool  # due means "look first" (a Watch); otherwise due means "start a Run"
    due_label: str  # how a list says when it is due: "<label> <time>"
    preview_count: int  # how many upcoming times a new Task shows

    def first_due(self, trigger: dict[str, Any], now: datetime) -> datetime:
        """When a new Task is first due. Raises `TaskError` if the settings are no good."""
        ...

    def next_due(self, trigger: dict[str, Any], now: datetime) -> datetime | None:
        """When it is due after firing at `now`; None when it has nothing left to do."""
        ...

    def upcoming(
        self, trigger: dict[str, Any], due_at: datetime, now: datetime, count: int
    ) -> list[datetime]:
        """The next `count` due times of an active Task that is next due at `due_at`."""
        ...

    def describe(self, trigger: dict[str, Any]) -> str:
        """What triggers it, in a few words."""
        ...

    def preview(self, times: Sequence[str]) -> str:
        """Tells the person when a new Task is next due (`times`: formatted local times)."""
        ...


class ScheduleKind:
    """Recurring: a five-field cron expression, read in the Task's time zone."""

    polled = False
    due_label = "next"
    preview_count = 3

    def first_due(self, trigger: dict[str, Any], now: datetime) -> datetime:
        return self._next(trigger, now)

    def next_due(self, trigger: dict[str, Any], now: datetime) -> datetime | None:
        return self._next(trigger, now)

    def upcoming(
        self, trigger: dict[str, Any], due_at: datetime, now: datetime, count: int
    ) -> list[datetime]:
        times: list[datetime] = []
        for _ in range(count):
            now = self._next(trigger, now)
            times.append(now)
        return times

    def describe(self, trigger: dict[str, Any]) -> str:
        return f"cron `{trigger['cron']}` ({trigger['tz']})"

    def preview(self, times: Sequence[str]) -> str:
        return f"Next runs: {'; '.join(times)}"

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

    polled = False
    due_label = "at"
    preview_count = 1

    def first_due(self, trigger: dict[str, Any], now: datetime) -> datetime:
        due = datetime.fromisoformat(trigger["at"])
        if due <= now:
            raise TaskError("that time is not in the future")
        return due

    def next_due(self, trigger: dict[str, Any], now: datetime) -> datetime | None:
        return None

    def upcoming(
        self, trigger: dict[str, Any], due_at: datetime, now: datetime, count: int
    ) -> list[datetime]:
        return [due_at]

    def describe(self, trigger: dict[str, Any]) -> str:
        return "once"

    def preview(self, times: Sequence[str]) -> str:
        return f"Next runs: {'; '.join(times)}"


WatchTarget = Literal["folder", "url"]


class WatchKind:
    """Polled: due every `trigger["interval"]` seconds, for as long as it is active. It watches
    a `folder` inside the workspace or a `url`."""

    polled = True
    due_label = "next check"
    preview_count = 1

    def first_due(self, trigger: dict[str, Any], now: datetime) -> datetime:
        return self._after(trigger, now)

    def next_due(self, trigger: dict[str, Any], now: datetime) -> datetime | None:
        return self._after(trigger, now)

    def upcoming(
        self, trigger: dict[str, Any], due_at: datetime, now: datetime, count: int
    ) -> list[datetime]:
        return [due_at]

    def describe(self, trigger: dict[str, Any]) -> str:
        target, name = self.target(trigger)
        return f"{target} {name} every {format_duration(trigger['interval'])}"

    def preview(self, times: Sequence[str]) -> str:
        return (
            f"First check: {times[0]} (it records the current content; a Run starts only when "
            "a later check finds the content changed)."
        )

    @staticmethod
    def target(trigger: dict[str, Any]) -> tuple[WatchTarget, str]:
        """What is watched: (`folder`, path relative to the workspace) or (`url`, the URL)."""
        if "folder" in trigger:
            return "folder", trigger["folder"]
        return "url", trigger["url"]

    @staticmethod
    def _after(trigger: dict[str, Any], now: datetime) -> datetime:
        return now + timedelta(seconds=trigger["interval"])


# One instance of each kind serves every Task of that kind: they hold no state.
TRIGGERS: Mapping[TaskKind, TriggerKind] = {
    "schedule": ScheduleKind(),
    "timer": TimerKind(),
    "watch": WatchKind(),
}
