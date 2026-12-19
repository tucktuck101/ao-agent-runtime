"""The system prompt the model gets: `agent.yaml`'s prompt followed by what only the Agent can
tell it, rebuilt before every model call so each part is current."""

from __future__ import annotations

from datetime import datetime


def system_prompt(
    configured: str, memory: str, now_local: datetime, zone_name: str, thread_id: str
) -> str:
    """`memory` is the Memory section (the index of what the Agent remembers)."""
    return "\n\n".join(
        [
            configured,
            memory,
            _time_section(now_local, zone_name),
            _thread_section(thread_id),
            _commands_section(),
        ]
    )


def _time_section(now_local: datetime, zone_name: str) -> str:
    """Tells the model the time, which it cannot know; Tasks are created against it."""
    return f"# Time\nThe current local time is {now_local:%A %Y-%m-%d %H:%M} ({zone_name})."


def _thread_section(thread_id: str) -> str:
    return (
        "# Current Thread\n\n"
        f"You are replying in Thread `{thread_id}`. Use this ID for `archive_thread` and "
        "`delete_thread` when the person means this Thread."
    )


def _commands_section() -> str:
    """The person's Permissions match whole commands, so how the model writes a command decides
    whether it asks again."""
    return (
        "# Running commands\n\n"
        "The person allows commands ahead of time with Permissions that match the whole command, "
        "and asks about the rest. Write each `bash` command plain: one program with its own "
        "options, no pipes (`| head`), no `2>&1` or other redirects, no `;`, `&&` or `||`, no "
        "`$(...)` or backticks, no newlines. Use the program's own options instead of a pipe "
        "(`--limit`, `--json`, `-n`), and run a second command for a second step. Prefer the "
        "same command you used before for the same goal over a new way of getting there."
    )
