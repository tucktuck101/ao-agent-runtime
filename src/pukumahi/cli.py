"""The `pukumahi` command line."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Sequence

from pukumahi.client import AgentClient, AgentError
from pukumahi.events import REPLY_DELTA, REPLY_FAILED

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
    send.add_argument("text", help="the message")
    send.add_argument("--thread", "-t", help="continue this Thread instead of starting one")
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
    async with AgentClient(url) as client:
        if no_wait:
            sent = await client.send_message(text, thread_id)
            print(sent.thread_id)
            return 0
        async with client.send_and_stream(text, thread_id) as reply:
            print(f"thread: {reply.sent.thread_id}", file=sys.stderr)
            async for event in reply:
                if event.type == REPLY_DELTA:
                    sys.stdout.write(event.data["text"])
                    sys.stdout.flush()
                elif event.type == REPLY_FAILED:
                    sys.stdout.write("\n")
                    print(f"error: {event.data['error']}", file=sys.stderr)
                    return 1
        sys.stdout.write("\n")
        return 0
