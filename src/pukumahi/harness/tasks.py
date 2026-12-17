"""Pure helpers for Tasks shared by the Agent and its clients: how a Task reads to a person,
and the short duration syntax of `/timer` (`90s`, `30m`, `2h`, `1h30m`, `1d`)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, tzinfo
from zoneinfo import ZoneInfo

from pukumahi.data.storage import Task

_DURATION = re.compile(r"(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", re.IGNORECASE)
_UNIT_SECONDS = (86_400, 3_600, 60, 1)


def parse_duration(text: str) -> int | None:
    """Seconds in a duration such as `1h30m`, or None if `text` is not one (or is zero)."""
    match = _DURATION.fullmatch(text.strip())
    if match is None or not any(match.groups()):
        return None
    total = sum(
        int(part) * unit for part, unit in zip(match.groups(), _UNIT_SECONDS, strict=True) if part
    )
    return total or None


def format_duration(seconds: float) -> str:
    """`5400` -> `1h30m` (the syntax `parse_duration` reads); sub-second parts are dropped."""
    remaining = int(seconds)
    parts: list[str] = []
    for unit, suffix in zip(_UNIT_SECONDS, "dhms", strict=True):
        count, remaining = divmod(remaining, unit)
        if count:
            parts.append(f"{count}{suffix}")
    return "".join(parts) or "0s"


def task_zone(task: Task) -> tzinfo:
    """The time zone the Task's times are shown in."""
    name = task.trigger.get("tz")
    return ZoneInfo(name) if isinstance(name, str) else UTC


def format_time(moment: datetime, zone: tzinfo) -> str:
    return moment.astimezone(zone).strftime("%Y-%m-%d %H:%M %Z")


def format_task(task: Task) -> str:
    """One line: id, kind, what triggers it and when it is next due, and its prompt."""
    zone = task_zone(task)
    if task.kind == "schedule":
        trigger = f"cron `{task.trigger['cron']}` ({task.trigger['tz']})"
    elif task.kind == "watch":
        what = f"folder {task.trigger['folder']}" if "folder" in task.trigger else None
        what = what or f"url {task.trigger['url']}"
        trigger = f"{what} every {format_duration(task.trigger['interval'])}"
    else:
        trigger = "once"
    when: str = task.status
    if task.status == "active" and task.next_due_at is not None:
        label = {"timer": "at", "watch": "next check"}.get(task.kind, "next")
        when = f"{label} {format_time(task.next_due_at, zone)}"
    flags = (["asks first"] if task.ask_before_run else []) + (
        ["keeps pending"] if task.skip_if_pending else []
    )
    asks = "".join(f", {flag}" for flag in flags)
    return f"#{task.id} {task.kind}: {trigger}, {when}{asks} | {task.prompt}"
