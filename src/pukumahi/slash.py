"""Slash commands: parsed in the CLI (shared by `pukumahi send` and the TUI) and mapped to the
same client API operations that the matching plain-language request makes the Agent perform.

    command = parse_slash(text)             # None: ordinary message; SlashError: bad command
    if command:
        outcome = await run_slash(SlashContext(client, thread_id, interactive=False), command)
        print(outcome.text)

To add a command, add an entry to `COMMANDS`: its usage line, a one-line summary for `/help`,
whether it takes an argument, and an async function from (context, argument) to the
`SlashOutcome`: the text shown to the person and, in the full-screen CLI, where to go next.
Add the command's plain-language twin to the parity table in `tests/test_command_parity.py`.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pukumahi.client import AgentClient
from pukumahi.data.memory import MemoryView
from pukumahi.harness.messages import AssistantMessage, Message, ToolCall, UserMessage
from pukumahi.harness.tasks import format_task, parse_duration
from pukumahi.harness.wire import ThreadView, retry_queued_text


class SlashError(Exception):
    """Unknown command or wrong arguments; the message is shown to the person."""


@dataclass(frozen=True)
class SlashCommand:
    name: str  # lower case, without the slash
    argument: str  # stripped; empty if none


@dataclass(frozen=True)
class SlashContext:
    """Where a command runs."""

    client: AgentClient
    thread_id: str | None  # the Thread the person is in: `send --thread`, the open or selected one
    interactive: bool  # the full-screen CLI (can navigate); False for `pukumahi send`


@dataclass(frozen=True)
class OpenThread:
    """Go to a Thread; `None` is a blank new Thread, started by the first message."""

    thread_id: str | None


class ToInbox:
    """Go back to the Inbox."""


@dataclass(frozen=True)
class SlashOutcome:
    text: str  # shown to the person ("" shows nothing)
    navigate: OpenThread | ToInbox | None = None  # honoured by the full-screen CLI only


@dataclass(frozen=True)
class SlashSpec:
    usage: str
    summary: str
    takes_argument: bool
    run: Callable[[SlashContext, str], Awaitable[SlashOutcome]]
    argument_optional: bool = False  # with `takes_argument`: the argument may be left out


# `/word`, optionally followed by whitespace and an argument. Text such as `/etc/hosts` has more
# slashes in its first word, so it is an ordinary message.
_COMMAND = re.compile(r"/([A-Za-z][A-Za-z-]*)(?:\s+(.*))?", re.DOTALL)


def parse_slash(text: str) -> SlashCommand | None:
    """The command in `text`, or None if it is an ordinary message. Raises `SlashError`."""
    match = _COMMAND.fullmatch(text.strip())
    if match is None:
        return None
    name, argument = match[1].lower(), (match[2] or "").strip()
    spec = COMMANDS.get(name)
    if spec is None:
        raise SlashError(f"unknown command: /{name}")
    if (bool(argument) and not spec.takes_argument) or (
        spec.takes_argument and not argument and not spec.argument_optional
    ):
        raise SlashError(f"usage: {spec.usage}")
    return SlashCommand(name, argument)


async def run_slash(context: SlashContext, command: SlashCommand) -> SlashOutcome:
    """Do the command. Raises `SlashError` if it makes no sense here, `AgentError` if the Agent
    refuses."""
    return await COMMANDS[command.name].run(context, command.argument)


# Memory


async def _remember(context: SlashContext, fact: str) -> SlashOutcome:
    return SlashOutcome(await context.client.remember(fact))


async def _forget(context: SlashContext, fact: str) -> SlashOutcome:
    return SlashOutcome(await context.client.forget(fact))


async def _memory(context: SlashContext, _: str) -> SlashOutcome:
    return SlashOutcome(format_memory(await context.client.get_memory()))


def format_memory(view: MemoryView) -> str:
    """What `/memory` shows: the index, then each topic file under its name."""
    parts = [view.index.strip() or "Memory is empty."]
    parts += [f"--- {name}.md ---\n{text.strip()}" for name, text in view.topics.items()]
    return "\n\n".join(parts)


# Tasks

_ASK_USAGE = "[--ask] [--skip-if-pending]"
_SCHEDULE_USAGE = (
    f"/schedule {_ASK_USAGE} <cron expression> <what to do>   e.g. /schedule 0 8 * * 1-5 check X"
)
_TIMER_USAGE = (
    f"/timer {_ASK_USAGE} <when> <what to do>   when: 90s, 30m, 2h, 1h30m, 1d or 2026-01-31T09:30"
)
_ASK_HELP = (
    "--ask: ask for approval before each run; --skip-if-pending: if the last run still waits "
    "for an approval, keep it and skip the next run (otherwise the next run replaces it)"
)


@dataclass(frozen=True)
class AskFlags:
    ask_before_run: bool = False
    skip_if_pending: bool = False


def split_flags(argument: str, usage: str) -> tuple[AskFlags, str]:
    """Leading `--ask` / `--skip-if-pending` flags of a Task command -> (flags, the rest). A
    word that starts with `--` after the first non-flag word is part of the prompt."""
    ask = skip = False
    rest = argument.lstrip()
    while rest.startswith("--"):
        flag, _, rest = rest.partition(" ")
        rest = rest.lstrip()
        if flag in ("--ask", "--ask-before-run"):
            ask = True
        elif flag == "--skip-if-pending":
            skip = True
        else:
            raise SlashError(f"unknown option {flag}\nusage: {usage}\n{_ASK_HELP}")
    return AskFlags(ask, skip), rest


_WATCH_USAGE = (
    f"/watch {_ASK_USAGE} <folder or http(s) URL> <how often: 90s, 5m, 2h, 1d> <what to do>   "
    "e.g. /watch notes 10m summarise what changed"
)


async def _watch(context: SlashContext, argument: str) -> SlashOutcome:
    flags, argument = split_flags(argument, _WATCH_USAGE)
    words = argument.split(None, 2)
    if len(words) < 3 or not words[2].strip():
        raise SlashError(f"usage: {_WATCH_USAGE}")
    target, every, prompt = words
    seconds = parse_duration(every)
    if seconds is None:
        raise SlashError(f"not a time interval: {every!r}\nusage: {_WATCH_USAGE}")
    client = context.client
    if target.lower().startswith(("http://", "https://")):
        task = await client.create_watch(
            prompt.strip(),
            seconds,
            url=target,
            ask_before_run=flags.ask_before_run,
            skip_if_pending=flags.skip_if_pending,
        )
    else:
        task = await client.create_watch(
            prompt.strip(),
            seconds,
            folder=target,
            ask_before_run=flags.ask_before_run,
            skip_if_pending=flags.skip_if_pending,
        )
    return SlashOutcome("Created " + format_task(task))


def split_schedule(argument: str) -> tuple[str, str]:
    """`/schedule` argument -> (cron, prompt): the cron expression is the first five words, or
    whatever is inside leading quotes."""
    if argument[0] in "\"'":
        cron, _, prompt = argument[1:].partition(argument[0])
    else:
        words = argument.split(None, 5)
        cron, prompt = " ".join(words[:5]), " ".join(words[5:])
    if not prompt.strip():
        raise SlashError(f"usage: {_SCHEDULE_USAGE}")
    return cron, prompt.strip()


async def _schedule(context: SlashContext, argument: str) -> SlashOutcome:
    flags, argument = split_flags(argument, _SCHEDULE_USAGE)
    if not argument:
        raise SlashError(f"usage: {_SCHEDULE_USAGE}")
    cron, prompt = split_schedule(argument)
    task = await context.client.create_schedule(
        cron, prompt, ask_before_run=flags.ask_before_run, skip_if_pending=flags.skip_if_pending
    )
    return SlashOutcome("Created " + format_task(task))


async def _timer(context: SlashContext, argument: str) -> SlashOutcome:
    flags, argument = split_flags(argument, _TIMER_USAGE)
    when, _, prompt = argument.partition(" ")
    if not prompt.strip():
        raise SlashError(f"usage: {_TIMER_USAGE}")
    seconds = parse_duration(when)
    client = context.client
    task = (
        await client.create_timer(
            prompt.strip(),
            in_seconds=seconds,
            ask_before_run=flags.ask_before_run,
            skip_if_pending=flags.skip_if_pending,
        )
        if seconds
        else await client.create_timer(
            prompt.strip(),
            at=when,
            ask_before_run=flags.ask_before_run,
            skip_if_pending=flags.skip_if_pending,
        )
    )
    return SlashOutcome("Created " + format_task(task))


async def _list(context: SlashContext, _: str) -> SlashOutcome:
    tasks = await context.client.list_tasks()
    return SlashOutcome("\n".join(map(format_task, tasks)) if tasks else "No active Tasks.")


async def _cancel(context: SlashContext, argument: str) -> SlashOutcome:
    task_id = argument.removeprefix("#")
    if not task_id.isdecimal():
        raise SlashError("usage: /cancel <task id>   (see /list)")
    return SlashOutcome("Cancelled " + format_task(await context.client.cancel_task(int(task_id))))


# Threads


def _current_thread(context: SlashContext, command: str) -> str:
    if context.thread_id is not None:
        return context.thread_id
    where = "open or select a Thread first" if context.interactive else "pass --thread <id>"
    raise SlashError(f"/{command} needs a Thread: {where}")


async def _new(context: SlashContext, _: str) -> SlashOutcome:
    if not context.interactive:
        raise SlashError(
            "/new is for the full-screen CLI; `pukumahi send` starts a new Thread "
            "when --thread is not given"
        )
    return SlashOutcome("", OpenThread(None))


async def _open(context: SlashContext, thread_id: str) -> SlashOutcome:
    view = await context.client.get_thread(thread_id)
    return SlashOutcome(format_transcript(view), OpenThread(thread_id))


async def _archive(context: SlashContext, _: str) -> SlashOutcome:
    thread_id = _current_thread(context, "archive")
    await context.client.archive_thread(thread_id)
    return SlashOutcome(f"Archived thread {thread_id}.", ToInbox())


async def _delete(context: SlashContext, _: str) -> SlashOutcome:
    thread_id = _current_thread(context, "delete")
    await context.client.delete_thread(thread_id)
    return SlashOutcome(f"Deleted thread {thread_id}.", ToInbox())


async def _retry(context: SlashContext, thread_id: str) -> SlashOutcome:
    """Run a failed Thread again: the one given, else the Thread the person is in."""
    thread_id = thread_id or _current_thread(context, "retry")
    sent = await context.client.retry_thread(thread_id)
    return SlashOutcome(retry_queued_text(sent.thread_id))


async def _help(context: SlashContext, _: str) -> SlashOutcome:
    return SlashOutcome(format_help())


def format_transcript(view: ThreadView) -> str:
    """What `/open` prints in `pukumahi send`: the Thread as plain text."""
    lines = [f"thread: {view.thread.id}"]
    for stored in view.messages:
        lines += _transcript_lines(stored.message)
    return "\n".join(lines)


def _transcript_lines(message: Message) -> list[str]:
    if isinstance(message, UserMessage):
        return [f"you: {message.text}"]
    if isinstance(message, AssistantMessage):
        lines = [message.text] if message.text else []
        lines += [_call_line(call) for call in message.tool_calls]
        return lines
    return []  # Tool results are detail; the Thread screen shows them


def _call_line(call: ToolCall) -> str:
    return f"[tool] {call.name}"


def format_help() -> str:
    return "\n".join(f"{spec.usage}  {spec.summary}" for spec in COMMANDS.values())


COMMANDS: dict[str, SlashSpec] = {
    "new": SlashSpec("/new", "Start a new Thread", False, _new),
    "open": SlashSpec("/open <thread>", "Open a Thread by its ID", True, _open),
    "archive": SlashSpec(
        "/archive", "Archive this Thread (hide it from the Inbox)", False, _archive
    ),
    "delete": SlashSpec("/delete", "Delete this Thread", False, _delete),
    "schedule": SlashSpec(
        _SCHEDULE_USAGE, "Create a recurring Task (--ask: approve each run first)", True, _schedule
    ),
    "timer": SlashSpec(
        _TIMER_USAGE, "Create a one-off Task (--ask: approve the run first)", True, _timer
    ),
    "watch": SlashSpec(
        _WATCH_USAGE, "Watch a folder or URL (--ask: approve each run first)", True, _watch
    ),
    "list": SlashSpec("/list", "List active Tasks", False, _list),
    "cancel": SlashSpec("/cancel <task id>", "Cancel a Task", True, _cancel),
    "remember": SlashSpec("/remember <fact>", "Save a fact to Memory", True, _remember),
    "forget": SlashSpec("/forget <fact>", "Remove a fact from Memory", True, _forget),
    "memory": SlashSpec("/memory", "Show what Memory holds", False, _memory),
    "retry": SlashSpec(
        "/retry [thread]",
        "Run a failed Thread again (this one if none given)",
        True,
        _retry,
        argument_optional=True,
    ),
    "help": SlashSpec("/help", "List the commands", False, _help),
}
