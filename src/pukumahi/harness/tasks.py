"""Pure helpers for Tasks shared by the Agent and its clients: how a Task reads to a person."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, tzinfo
from zoneinfo import ZoneInfo

from pukumahi.data.storage import Task
from pukumahi.harness.triggers import TRIGGERS


def task_zone(task: Task) -> tzinfo:
    """The time zone the Task's times are shown in."""
    name = task.trigger.get("tz")
    return ZoneInfo(name) if isinstance(name, str) else UTC


def format_time(moment: datetime, zone: tzinfo) -> str:
    return moment.astimezone(zone).strftime("%Y-%m-%d %H:%M %Z")


def format_task(task: Task) -> str:
    """One line: id, kind, what triggers it and when it is next due, and its prompt."""
    kind = TRIGGERS[task.kind]
    when: str = task.status
    if task.status == "active" and task.next_due_at is not None:
        when = f"{kind.due_label} {format_time(task.next_due_at, task_zone(task))}"
    flags = (["asks first"] if task.ask_before_run else []) + (
        ["keeps pending"] if task.skip_if_pending else []
    )
    asks = "".join(f", {flag}" for flag in flags)
    return f"#{task.id} {task.kind}: {kind.describe(task.trigger)}, {when}{asks} | {task.prompt}"


def format_task_list(tasks: Sequence[Task]) -> str:
    return "\n".join(map(format_task, tasks)) if tasks else "No active Tasks."
