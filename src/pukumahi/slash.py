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


COMMANDS: dict[str, SlashSpec] = {
    "remember": SlashSpec("/remember <fact>", True, _remember),
    "forget": SlashSpec("/forget <fact>", True, _forget),
    "memory": SlashSpec("/memory", False, _memory),
    "retry": SlashSpec("/retry <thread>", True, _retry),
}
