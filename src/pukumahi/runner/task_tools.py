"""The Task Tools: create a Schedule, a Timer or a Watch, list Tasks, cancel a Task.

Not gated by Permissions (the Agent creates Tasks without asking). Each result says exactly
what was stored so the Agent can report it: the cron expression, the time zone and the next
firing times in local time.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any

from pukumahi.data.storage import Task, TaskNotActive, TaskNotFound
from pukumahi.harness.provider import ToolSpec
from pukumahi.harness.scheduler import Scheduler, TaskError
from pukumahi.harness.tasks import format_task, format_time, task_zone
from pukumahi.harness.tools import Tool, ToolError, ToolOutput

_PROMPT = (
    "What to do each time it runs, as an instruction to yourself, without the timing "
    "(for 'every weekday at 8, check X' the prompt is 'check X')."
)


_ASK_PROPERTIES: dict[str, Any] = {
    "ask_before_run": {
        "type": "boolean",
        "description": "True only if the person asked to be asked for approval before each run "
        "of this task: every run then waits in its Thread for their approval before it starts. "
        "Omit otherwise.",
    },
    "skip_if_pending": {
        "type": "boolean",
        "description": "Only with ask_before_run, and only if the person asked to keep an "
        "unanswered approval and skip the next run instead of replacing it with the new "
        "run's approval (the default replaces it). Omit otherwise.",
    },
}


def _ask_options(args: dict[str, Any]) -> dict[str, bool]:
    options = {}
    for name in _ASK_PROPERTIES:
        value = args.get(name, False)
        if not isinstance(value, bool):
            raise ToolError(f"{name} must be true or false")
        options[name] = value
    return options


def task_tools(scheduler: Scheduler) -> list[Tool]:
    async def create_schedule(args: dict[str, Any]) -> ToolOutput:
        task = await _guard(
            scheduler.create_schedule(
                _text(args, "cron"), _text(args, "prompt"), **_ask_options(args)
            )
        )
        return ToolOutput(_created(scheduler, task))

    async def create_timer(args: dict[str, Any]) -> ToolOutput:
        in_seconds, at = args.get("in_seconds"), args.get("at")
        if in_seconds is not None and (
            isinstance(in_seconds, bool) or not isinstance(in_seconds, int | float)
        ):
            raise ToolError("in_seconds must be a number")
        if at is not None and not isinstance(at, str):
            raise ToolError("at must be a string")
        task = await _guard(
            scheduler.create_timer(
                _text(args, "prompt"), in_seconds=in_seconds, at=at, **_ask_options(args)
            )
        )
        return ToolOutput(_created(scheduler, task))

    async def create_watch(args: dict[str, Any]) -> ToolOutput:
        interval = args.get("interval_seconds")
        if interval is None:
            raise ToolError(
                "interval_seconds is required and the person has not said how often to check. "
                "Ask them, and create the Watch only once they have answered."
            )
        if isinstance(interval, bool) or not isinstance(interval, int | float):
            raise ToolError("interval_seconds must be a number of seconds (5 minutes is 300)")
        folder, url = args.get("folder"), args.get("url")
        if (folder is not None and not isinstance(folder, str)) or (
            url is not None and not isinstance(url, str)
        ):
            raise ToolError("folder and url must be strings")
        task = await _guard(
            scheduler.create_watch(
                _text(args, "prompt"), interval, folder=folder, url=url, **_ask_options(args)
            )
        )
        return ToolOutput(_created(scheduler, task))

    async def list_tasks(args: dict[str, Any]) -> ToolOutput:
        tasks = await scheduler.list_tasks()
        return ToolOutput("\n".join(map(format_task, tasks)) if tasks else "No active Tasks.")

    async def cancel_task(args: dict[str, Any]) -> ToolOutput:
        task_id = args.get("id")
        if isinstance(task_id, bool) or not isinstance(task_id, int):
            raise ToolError("id must be an integer Task id (see list_tasks)")
        try:
            task = await scheduler.cancel_task(task_id)
        except (TaskNotFound, TaskNotActive) as exc:
            raise ToolError(str(exc)) from exc
        return ToolOutput(f"Cancelled: {format_task(task)}")

    return [
        Tool(
            ToolSpec(
                "create_schedule",
                "Create a Schedule: a Task that runs at recurring times, starting a new Thread "
                "each time. The cron expression is read in the person's local time zone. "
                "Create it straight away without asking, then tell the person what you created "
                "(the cron expression and when it runs next). 'Every weekday at 8' is "
                "'0 8 * * 1-5'.",
                _schema(
                    {
                        "cron": _string(
                            "Five-field cron expression: minute hour day-of-month month weekday."
                        ),
                        "prompt": _string(_PROMPT),
                        **_ASK_PROPERTIES,
                    },
                    ["cron", "prompt"],
                ),
            ),
            create_schedule,
            gated=False,
        ),
        Tool(
            ToolSpec(
                "create_timer",
                "Create a Timer: a Task that runs once, later, in a new Thread. Give either "
                "`in_seconds` (relative: 'in two hours' is 7200) or `at` (an absolute local "
                "date and time such as 2026-01-31T09:30, using the current time you were "
                "told). Create it straight away without asking, then tell the person what "
                "you created and when it runs.",
                _schema(
                    {
                        "prompt": _string(_PROMPT),
                        "in_seconds": {
                            "type": "number",
                            "description": "Seconds from now until it runs.",
                        },
                        "at": _string("Local date and time it runs, ISO format."),
                        **_ASK_PROPERTIES,
                    },
                    ["prompt"],
                ),
            ),
            create_timer,
            gated=False,
        ),
        Tool(
            ToolSpec(
                "create_watch",
                "Create a Watch: a Task that checks a folder in the workspace or a URL at a "
                "fixed interval and starts a Run, in a new Thread, only when its content has "
                "changed since the last check (the first check just records the current "
                "content). Give exactly one of `folder` and `url`. The interval is REQUIRED: "
                "if the person did not say how often to check, do NOT guess and do not call "
                "this tool yet. Ask them how often first, then create the Watch with their "
                "answer. Once the interval is known, create it straight away without asking "
                "anything else, then tell the person what you created. For a URL the whole "
                "response is compared, so pages that embed the time change on every check.",
                _schema(
                    {
                        "prompt": _string(
                            "What to do each time the content changes, as an instruction to "
                            "yourself, without the timing (for 'watch notes/ every 10 minutes "
                            "and summarise what changed' the prompt is 'summarise what "
                            "changed'). You are told what changed at the start of the Run."
                        ),
                        "interval_seconds": {
                            "type": "number",
                            "description": "Seconds between checks: 'every 5 minutes' is 300. "
                            "Required; ask the person if they did not say.",
                        },
                        "folder": _string(
                            "A folder inside the workspace, relative to its root ('.' is the "
                            "whole workspace)."
                        ),
                        "url": _string("An http or https URL."),
                        **_ASK_PROPERTIES,
                    },
                    ["prompt", "interval_seconds"],
                ),
            ),
            create_watch,
            gated=False,
        ),
        Tool(
            ToolSpec(
                "list_tasks",
                "List the active Tasks (Schedules, Timers and Watches) with their ids.",
                _schema({}, []),
            ),
            list_tasks,
            gated=False,
        ),
        Tool(
            ToolSpec(
                "cancel_task",
                "Cancel a Task by id (see list_tasks) so it never runs again.",
                _schema({"id": {"type": "integer", "description": "The Task id."}}, ["id"]),
            ),
            cancel_task,
            gated=False,
        ),
    ]


async def _guard(work: Awaitable[Task]) -> Task:
    try:
        return await work
    except TaskError as exc:
        raise ToolError(str(exc)) from exc


def _created(scheduler: Scheduler, task: Task) -> str:
    zone = task_zone(task)
    if task.kind == "watch":
        first = format_time(scheduler.upcoming(task, 1)[0], zone)
        return (
            f"Created {format_task(task)}\n"
            f"First check: {first} (it records the current content; a Run starts only when "
            "a later check finds the content changed)."
        )
    upcoming = "; ".join(format_time(t, zone) for t in scheduler.upcoming(task, 3))
    return f"Created {format_task(task)}\nNext runs: {upcoming}"


def _text(args: dict[str, Any], name: str) -> str:
    value = args.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{name} must be a non-empty string")
    return value


def _string(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required}
