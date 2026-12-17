"""The Thread Tools: `list_threads`, `archive_thread`, `retry_thread` and `delete_thread`, so
the person can manage their Inbox in plain language (the Slash commands do the same through the
client API).

All but `delete_thread` are ungated: they are harmless and reversible. `delete_thread` is the
one Tool here whose effect cannot be undone.
"""

from __future__ import annotations

from typing import Any, Protocol

from pukumahi.data.storage import ThreadNotFailed, ThreadNotFound, ThreadSummary
from pukumahi.harness.messages import preview
from pukumahi.harness.provider import ToolSpec
from pukumahi.harness.tools import Tool, ToolError, ToolOutput
from pukumahi.harness.wire import SentMessage, retry_queued_text

LISTED = 50  # Threads `list_threads` shows (newest first)


class ThreadOps(Protocol):
    """What the Agent offers; the Tools and the client API call the same operations."""

    async def list_threads(self) -> list[ThreadSummary]: ...
    async def archive_thread(self, thread_id: str) -> None: ...
    async def delete_thread(self, thread_id: str) -> None: ...
    async def retry_thread(self, thread_id: str) -> SentMessage: ...


def thread_tools(ops: ThreadOps) -> list[Tool]:
    thread_id = {
        "type": "object",
        "properties": {
            "thread_id": {
                "type": "string",
                "description": "Thread ID: the current Thread's (see the system prompt) or one "
                "from `list_threads`.",
            }
        },
        "required": ["thread_id"],
    }
    return [
        Tool(
            ToolSpec(
                "list_threads",
                "List the Threads in the person's Inbox, newest first, with their IDs. Use it "
                "to find a Thread the person means before archiving or deleting it.",
                {"type": "object", "properties": {}},
            ),
            lambda args: _list(ops),
            gated=False,
        ),
        Tool(
            ToolSpec(
                "archive_thread",
                "Archive a Thread: it leaves the Inbox (it comes back if the person writes in "
                "it again). Use when the person asks to archive a Thread.",
                thread_id,
            ),
            lambda args: _archive(ops, args),
            gated=False,
        ),
        Tool(
            ToolSpec(
                "retry_thread",
                "Run a failed Thread again, e.g. when the person asks to retry it.",
                thread_id,
            ),
            lambda args: _retry(ops, args),
            gated=False,
        ),
        Tool(
            ToolSpec(
                "delete_thread",
                "Permanently delete a Thread and everything in it. Use only when the person "
                "asks to delete a Thread. If it is the current Thread, the conversation ends "
                "there.",
                thread_id,
            ),
            lambda args: _delete(ops, args),
        ),
    ]


def _thread_id(arguments: dict[str, Any]) -> str:
    value = arguments.get("thread_id")
    if not isinstance(value, str) or not value.strip():
        raise ToolError("missing or invalid argument: thread_id must be a string")
    return value.strip()


async def _list(ops: ThreadOps) -> ToolOutput:
    summaries = await ops.list_threads()
    if not summaries:
        return ToolOutput("The Inbox is empty.")
    lines = [
        f"{s.thread.id}{' (unread)' if s.unread else ''}: {preview(s.last_message.message)[:100]}"
        for s in summaries[:LISTED]
    ]
    if len(summaries) > LISTED:
        lines.append(f"... and {len(summaries) - LISTED} older Threads")
    return ToolOutput("\n".join(lines))


async def _archive(ops: ThreadOps, arguments: dict[str, Any]) -> ToolOutput:
    thread_id = _thread_id(arguments)
    try:
        await ops.archive_thread(thread_id)
    except ThreadNotFound as exc:
        raise ToolError(str(exc)) from None
    return ToolOutput(f"Archived thread {thread_id}.")


async def _delete(ops: ThreadOps, arguments: dict[str, Any]) -> ToolOutput:
    thread_id = _thread_id(arguments)
    try:
        await ops.delete_thread(thread_id)
    except ThreadNotFound as exc:
        raise ToolError(str(exc)) from None
    return ToolOutput(f"Deleted thread {thread_id}.")


async def _retry(ops: ThreadOps, arguments: dict[str, Any]) -> ToolOutput:
    thread_id = _thread_id(arguments)
    try:
        await ops.retry_thread(thread_id)
    except (ThreadNotFound, ThreadNotFailed) as exc:
        raise ToolError(str(exc)) from None
    return ToolOutput(retry_queued_text(thread_id))
