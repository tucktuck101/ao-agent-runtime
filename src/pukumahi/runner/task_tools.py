"""The Task Tools: create a Schedule, a Timer or a Watch, list Tasks, cancel a Task.

Not gated by Permissions (the Agent creates Tasks without asking). Each result says exactly
what was stored so the Agent can report it: the cron expression, the time zone and the next
firing times in local time.
"""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable, Collection
from typing import Any

from pukumahi.data.storage import RunOptions, Task, TaskNotActive, TaskNotFound
from pukumahi.harness.durations import format_duration
from pukumahi.harness.provider import ToolSpec
from pukumahi.harness.scheduler import Scheduler
from pukumahi.harness.tasks import format_task, format_task_list, format_time, task_zone
from pukumahi.harness.tools import Tool, ToolError, ToolOutput
from pukumahi.harness.triggers import TRIGGERS, TaskError

_PROMPT = (
    "What to do each time it runs, as an instruction to yourself, without the timing "
    "(for 'every weekday at 8, check X' the prompt is 'check X') and without any request "
    "for approval (for 'every hour, ask me first, check X' the prompt is 'check X' and "
    "ask_before_run is true)."
)


_ASK_PROPERTIES: dict[str, Any] = {
    "ask_before_run": {
        "type": "boolean",
        "description": "True only if the person asked to be asked for approval before each run "
        "of this task: every run then waits in its Thread for their approval before it starts. "
        "That is all the asking there is: do not also write 'ask for approval' into the "
        "prompt. Omit otherwise.",
    },
    "skip_if_pending": {
        "type": "boolean",
        "description": "True only if the person asked to keep an unanswered approval (of the "
        "last run) and skip the next run instead of letting the next run replace it (the "
        "default). Omit otherwise.",
    },
}


def _run_options(args: dict[str, Any]) -> RunOptions:
    flags = {}
    for name in _ASK_PROPERTIES:
        value = args.get(name, False)
        if not isinstance(value, bool):
            raise ToolError(f"{name} must be true or false")
        flags[name] = value
    return RunOptions(**flags)


def _interval_the_person_gave(interval: object, stated: Collection[float]) -> float:
    """`interval` (seconds, as the model gave it) if it is one of the `stated` intervals, the
    person's own; otherwise raise a `ToolError` that tells the model to ask, or what they said."""
    if not stated:
        raise ToolError(
            "The person has not said how often to check, so no Watch was created. Do not choose "
            "an interval yourself, not even a default or one that seems sensible. Ask them how "
            "often to check (for example 'every 10 minutes' or 'hourly') and wait for their "
            "reply; create the Watch once they have given an interval."
        )
    if interval is not None and (
        isinstance(interval, bool) or not isinstance(interval, int | float)
    ):
        raise ToolError("interval_seconds must be a number of seconds (5 minutes is 300)")
    if interval is not None:
        for seconds in stated:
            if math.isclose(interval, seconds, abs_tol=1e-6):
                return seconds
    said = ", ".join(f"{format_duration(s)} ({s:g} seconds)" for s in sorted(stated))
    if len(stated) == 1:
        advice = f"Call create_watch again with interval_seconds {next(iter(stated)):g}."
    else:
        advice = (
            "Call create_watch again with the one they meant, or ask them which if it is not clear."
        )
    raise ToolError(
        f"interval_seconds is not what the person said. They said to check every {said}. {advice}"
    )


def task_tools(
    scheduler: Scheduler, stated_intervals: Callable[[], Collection[float]]
) -> list[Tool]:
    """`stated_intervals` gives the intervals the person said in the request being answered."""

    async def create_schedule(args: dict[str, Any]) -> ToolOutput:
        task = await _guard(
            scheduler.create_schedule(
                _text(args, "cron"), _text(args, "prompt"), _run_options(args)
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
                _text(args, "prompt"), in_seconds=in_seconds, at=at, options=_run_options(args)
            )
        )
        return ToolOutput(_created(scheduler, task))

    async def create_watch(args: dict[str, Any]) -> ToolOutput:
        interval = _interval_the_person_gave(args.get("interval_seconds"), stated_intervals())
        folder, url = args.get("folder"), args.get("url")
        if (folder is not None and not isinstance(folder, str)) or (
            url is not None and not isinstance(url, str)
        ):
            raise ToolError("folder and url must be strings")
        task = await _guard(
            scheduler.create_watch(
                _text(args, "prompt"), interval, folder=folder, url=url, options=_run_options(args)
            )
        )
        return ToolOutput(_created(scheduler, task))

    async def list_tasks(args: dict[str, Any]) -> ToolOutput:
        return ToolOutput(format_task_list(await scheduler.list_tasks()))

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
                "each time. Use it for any request that says how often something should "
                "happen ('every hour', 'daily', 'on weekdays'), and call it first: do not do "
                "the work yourself before creating it, the runs do the work. The cron expression "
                "is read in the person's local time zone. "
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
                "Create a Timer: a Task that runs once, later, in a new Thread. Use it for any "
                "request to do something later ('in two hours', 'tomorrow at 9'), and call it "
                "first: do not do the work yourself now, the run does it. Give either "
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
                "content). Use it for 'when X changes' requests, and call it first: do not "
                "read the folder or URL yourself to start with. Give exactly one of `folder` and "
                "`url`. How often to check is the person's to say, never yours: if their "
                'request does not say ("every 10 minutes", "hourly"), do NOT guess, do not '
                "pick a default and do not call this tool yet. Ask them how often first; the "
                "tool refuses an interval they did not give. Once they have said, create it "
                "straight away without asking anything else, then tell the person what you "
                "created. For a URL the whole "
                "response is compared, so pages that embed the time change on every check.",
                _schema(
                    {
                        "prompt": _string(
                            "What to do each time the content changes, as an instruction to "
                            "yourself, without the timing (for 'watch notes/ every 10 minutes "
                            "and summarise what changed' the prompt is 'summarise what "
                            "changed'). Never include a request for approval: set ask_before_run "
                            "instead. You are told what changed at the start of the Run."
                        ),
                        "interval_seconds": {
                            "type": "number",
                            "description": "Seconds between checks, exactly as the person said "
                            "it: 'every 5 minutes' is 300. Leave it out, and ask the person, if "
                            "they did not say; never make one up.",
                        },
                        "folder": _string(
                            "A folder inside the workspace, relative to its root ('.' is the "
                            "whole workspace)."
                        ),
                        "url": _string("An http or https URL."),
                        **_ASK_PROPERTIES,
                    },
                    ["prompt"],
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
    kind = TRIGGERS[task.kind]
    zone = task_zone(task)
    times = [format_time(t, zone) for t in scheduler.upcoming(task, kind.preview_count)]
    return f"Created {format_task(task)}\n{kind.preview(times)}"


def _text(args: dict[str, Any], name: str) -> str:
    value = args.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{name} must be a non-empty string")
    return value


def _string(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required}
