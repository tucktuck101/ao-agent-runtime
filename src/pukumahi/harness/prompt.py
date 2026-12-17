"""The system prompt the model gets: `agent.yaml`'s prompt followed by what only the Agent can
tell it, rebuilt before every model call so each part is current."""

from __future__ import annotations

from datetime import datetime


def system_prompt(
    configured: str, memory: str, now_local: datetime, zone_name: str, thread_id: str
) -> str:
    """`memory` is the Memory section (the index of what the Agent remembers)."""
    return "\n\n".join(
        [configured, memory, _time_section(now_local, zone_name), _thread_section(thread_id)]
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
