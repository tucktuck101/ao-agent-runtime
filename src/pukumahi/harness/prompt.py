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
            _tasks_section(),
            _thread_section(thread_id),
            _commands_section(),
        ]
    )


def _time_section(now_local: datetime, zone_name: str) -> str:
    """Tells the model the time, which it cannot know; Tasks are created against it."""
    return f"# Time\nThe current local time is {now_local:%A %Y-%m-%d %H:%M} ({zone_name})."


def _tasks_section() -> str:
    """Models given 'read X and tell me, every hour' start doing X now, with whatever Tool is
    at hand, instead of creating the Task; and they write the approval request into the Run's
    prompt. This is what steers both, the same for every `agent.yaml`."""
    return (
        "# Requests with a time\n\n"
        'When a request says when or how often the work should happen ("every hour", '
        '"daily", "every weekday at 8", "in two hours", "tomorrow at 9", "when this '
        'folder or page changes"), the request is to create a Task, not to do the work now. '
        "Your first Tool call is `create_schedule` (repeating), `create_timer` (once, later) or "
        "`create_watch` (when something changes). Do not run `bash`, read files or search "
        "first to try the work out: the Task's Runs do the work, each in its own Thread, with "
        "the Tools they need. Once it is created, tell the person what you created and when it "
        "runs, and stop; do not do the work in this Thread as well.\n\n"
        "A Watch also needs how often to check, and only the person can say. If their request "
        'does not give an interval ("every 10 minutes", "hourly"), do not call `create_watch` '
        "and do not pick one, not even a sensible default: ask how often, then create the Watch "
        "once they have answered. The person is always asked to confirm the interval before a "
        "Watch you create exists; if they deny it, ask what they want instead.\n\n"
        "If the person wants to approve each Run, set `ask_before_run` on the Task. The Task's "
        "prompt then says only what to do; never put a request for approval in it, because the "
        "approval is asked before the Run starts and the Run itself must not ask again.\n\n"
        "A Run's own prompt is the work to do right now: do it, and do not create another Task "
        "for it."
    )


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
