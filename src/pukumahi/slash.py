"""Slash commands: parsed in the CLI (shared by `pukumahi send` and the TUI) and mapped to the
same client API operations that the matching plain-language request makes the Agent perform.

    command = parse_slash(text)             # None: ordinary message; SlashError: bad command
    if command: print(await run_slash(client, command))

To add a command, add an entry to `COMMANDS`: its usage line, whether it takes an argument,
and an async function from (client, argument) to the text shown to the person.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pukumahi.client import AgentClient
from pukumahi.data.memory import MemoryView
from pukumahi.tasks import format_task, parse_duration
from pukumahi.wire import retry_queued_text


class SlashError(Exception):
    """Unknown command or wrong arguments; the message is shown to the person."""


@dataclass(frozen=True)
class SlashCommand:
    name: str  # lower case, without the slash
    argument: str  # stripped; empty if none


@dataclass(frozen=True)
class SlashSpec:
    usage: str
    takes_argument: bool
    run: Callable[[AgentClient, str], Awaitable[str]]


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
    if spec.takes_argument != bool(argument):
        raise SlashError(f"usage: {spec.usage}")
    return SlashCommand(name, argument)


async def run_slash(client: AgentClient, command: SlashCommand) -> str:
    """Do the command; returns the text to show. Raises `AgentError` if the Agent refuses."""
    return await COMMANDS[command.name].run(client, command.argument)


async def _remember(client: AgentClient, fact: str) -> str:
    return await client.remember(fact)


async def _forget(client: AgentClient, fact: str) -> str:
    return await client.forget(fact)


async def _retry(client: AgentClient, thread_id: str) -> str:
    return retry_queued_text((await client.retry_thread(thread_id)).thread_id)


async def _memory(client: AgentClient, _: str) -> str:
    return format_memory(await client.get_memory())


def format_memory(view: MemoryView) -> str:
    """What `/memory` shows: the index, then each topic file under its name."""
    parts = [view.index.strip() or "Memory is empty."]
    parts += [f"--- {name}.md ---\n{text.strip()}" for name, text in view.topics.items()]
    return "\n\n".join(parts)


# Tasks

_SCHEDULE_USAGE = "/schedule <cron expression> <what to do>   e.g. /schedule 0 8 * * 1-5 check X"
_TIMER_USAGE = "/timer <when> <what to do>   when: 90s, 30m, 2h, 1h30m, 1d or 2026-01-31T09:30"


_WATCH_USAGE = (
    "/watch <folder or http(s) URL> <how often: 90s, 5m, 2h, 1d> <what to do>   "
    "e.g. /watch notes 10m summarise what changed"
)


async def _watch(client: AgentClient, argument: str) -> str:
    words = argument.split(None, 2)
    if len(words) < 3 or not words[2].strip():
        raise SlashError(f"usage: {_WATCH_USAGE}")
    target, every, prompt = words
    seconds = parse_duration(every)
    if seconds is None:
        raise SlashError(f"not a time interval: {every!r}\nusage: {_WATCH_USAGE}")
    if target.lower().startswith(("http://", "https://")):
        task = await client.create_watch(prompt.strip(), seconds, url=target)
    else:
        task = await client.create_watch(prompt.strip(), seconds, folder=target)
    return "Created " + format_task(task)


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


async def _schedule(client: AgentClient, argument: str) -> str:
    cron, prompt = split_schedule(argument)
    return "Created " + format_task(await client.create_schedule(cron, prompt))


async def _timer(client: AgentClient, argument: str) -> str:
    when, _, prompt = argument.partition(" ")
    if not prompt.strip():
        raise SlashError(f"usage: {_TIMER_USAGE}")
    seconds = parse_duration(when)
    task = (
        await client.create_timer(prompt.strip(), in_seconds=seconds)
        if seconds
        else await client.create_timer(prompt.strip(), at=when)
    )
    return "Created " + format_task(task)


async def _list(client: AgentClient, _: str) -> str:
    tasks = await client.list_tasks()
    return "\n".join(map(format_task, tasks)) if tasks else "No active Tasks."


async def _cancel(client: AgentClient, argument: str) -> str:
    task_id = argument.removeprefix("#")
    if not task_id.isdecimal():
        raise SlashError("usage: /cancel <task id>   (see /list)")
    return "Cancelled " + format_task(await client.cancel_task(int(task_id)))


COMMANDS: dict[str, SlashSpec] = {
    "schedule": SlashSpec(_SCHEDULE_USAGE, True, _schedule),
    "timer": SlashSpec(_TIMER_USAGE, True, _timer),
    "watch": SlashSpec(_WATCH_USAGE, True, _watch),
    "list": SlashSpec("/list", False, _list),
    "cancel": SlashSpec("/cancel <task id>", True, _cancel),
    "remember": SlashSpec("/remember <fact>", True, _remember),
    "forget": SlashSpec("/forget <fact>", True, _forget),
    "memory": SlashSpec("/memory", False, _memory),
    "retry": SlashSpec("/retry <thread>", True, _retry),
}
