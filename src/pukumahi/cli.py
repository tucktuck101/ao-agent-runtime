"""The `pukumahi` command line."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from typing import Any

from pukumahi.client import AgentClient, AgentError
from pukumahi.events import REPLY_DELTA, REPLY_FAILED, TOOL_FINISHED, TOOL_STARTED

DEFAULT_URL = "http://127.0.0.1:8765"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pukumahi",
        description="Talk to the Pukumahi Agent. Without a command, opens the Inbox.",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("PUKUMAHI_URL", DEFAULT_URL),
        help=f"Agent address (default: $PUKUMAHI_URL or {DEFAULT_URL})",
    )
    commands = parser.add_subparsers(dest="command", metavar="command")
    send = commands.add_parser("send", help="send a message and print the reply")
    send.add_argument("text", help="the message, or a slash command (/retry)")
    send.add_argument(
        "--thread", "-t", help="continue this Thread instead of starting one (/retry: the one)"
    )
    send.add_argument(
        "--no-wait", action="store_true", help="print the Thread ID and return without the reply"
    )
    args = parser.parse_args(argv)
    if args.command is None:
        from pukumahi.tui import run  # Textual is only loaded for the full-screen interface

        return run(args.url)
    try:
        return asyncio.run(_send(args.url, args.text, args.thread, args.no_wait))
    except AgentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


async def _send(url: str, text: str, thread_id: str | None, no_wait: bool) -> int:
    retry = text.strip() == "/retry"
    if retry and thread_id is None:
        print("error: /retry needs the failed Thread: use --thread ID", file=sys.stderr)
        return 1
    async with AgentClient(url) as client:
        if no_wait:
            if retry:
                assert thread_id is not None
                sent = await client.retry_thread(thread_id)
            else:
                sent = await client.send_message(text, thread_id)
            print(sent.thread_id)
            return 0
        replying = (
            client.retry_and_stream(thread_id)
            if retry and thread_id is not None
            else client.send_and_stream(text, thread_id)
        )
        async with replying as reply:
            print(f"thread: {reply.sent.thread_id}", file=sys.stderr)
            at_line_start = True

            def write(chunk: str) -> None:
                nonlocal at_line_start
                if not chunk:
                    return
                sys.stdout.write(chunk)
                sys.stdout.flush()
                at_line_start = chunk.endswith("\n")

            async for event in reply:
                if event.type == REPLY_DELTA:
                    write(event.data["text"])
                elif event.type == TOOL_STARTED:
                    write(("" if at_line_start else "\n") + describe_call(event.data) + "\n")
                elif event.type == TOOL_FINISHED:
                    write(describe_result(event.data))
                elif event.type == REPLY_FAILED:
                    write("" if at_line_start else "\n")
                    print(f"error: {event.data['error']}", file=sys.stderr)
                    return 1
            write("" if at_line_start else "\n")
        return 0


RESULT_LINES_SHOWN = 8
RESULT_LINE_WIDTH = 200


def describe_call(data: dict[str, Any]) -> str:
    """One line for a Tool call, as shown inline in `send` output."""
    name, arguments = data["name"], data["arguments"]
    if name in ("read", "write") and isinstance(arguments.get("path"), str):
        return f"[tool] {name} {arguments['path']}"
    if name == "bash" and isinstance(arguments.get("command"), str):
        first, *more = arguments["command"].splitlines() or [""]
        return f"[tool] bash: {first}{' ...' if more else ''}"
    return f"[tool] {name} {json.dumps(arguments)}"


def describe_result(data: dict[str, Any]) -> str:
    """The first few lines of a Tool result, indented under its call."""
    lines = data["text"].splitlines()
    if data["is_error"] and lines:
        lines[0] = f"error: {lines[0]}"
    shown = [line[:RESULT_LINE_WIDTH] for line in lines[:RESULT_LINES_SHOWN]]
    if len(lines) > RESULT_LINES_SHOWN:
        shown.append(f"... ({len(lines) - RESULT_LINES_SHOWN} more lines)")
    return "".join(f"  {line}\n" for line in shown)
