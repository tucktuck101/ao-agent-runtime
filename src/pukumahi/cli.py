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
from pukumahi.data.storage import ApprovalAnswer
from pukumahi.harness.events import (
    APPROVAL_REQUESTED,
    REPLY_DELTA,
    REPLY_FAILED,
    TOOL_FINISHED,
    TOOL_STARTED,
)
from pukumahi.slash import SlashCommand, SlashContext, SlashError, parse_slash, run_slash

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
    send = commands.add_parser(
        "send",
        help="send a message and print the reply",
        description="Send a message and print the reply. A message that is a Slash command "
        "(/schedule, /timer, /watch, /list, /cancel, /remember, /forget, /memory, /open <thread>, "
        "/archive, /delete, /help, /retry [thread]) runs that command instead; /archive, /delete "
        "and a bare /retry act on the Thread given by --thread.",
    )
    send.add_argument("text", help="the message or Slash command")
    send.add_argument("--thread", "-t", help="continue this Thread instead of starting one")
    send.add_argument(
        "--no-wait", action="store_true", help="print the Thread ID and return without the reply"
    )
    args = parser.parse_args(argv)
    if args.command is None:
        from pukumahi.tui import run  # Textual is only loaded for the full-screen interface

        return run(args.url)
    try:
        command = parse_slash(args.text)
        if command is not None:
            return asyncio.run(_slash(args.url, command, args.thread))
        return asyncio.run(_send(args.url, args.text, args.thread, args.no_wait))
    except SlashError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except AgentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


async def _slash(url: str, command: SlashCommand, thread_id: str | None) -> int:
    async with AgentClient(url) as client:
        outcome = await run_slash(SlashContext(client, thread_id, interactive=False), command)
        print(outcome.text)
    return 0


async def _send(url: str, text: str, thread_id: str | None, no_wait: bool) -> int:
    async with AgentClient(url) as client:
        if no_wait:
            sent = await client.send_message(text, thread_id)
            print(sent.thread_id)
            return 0
        async with client.send_and_stream(text, thread_id) as reply:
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
                elif event.type == APPROVAL_REQUESTED:
                    write("" if at_line_start else "\n")
                    await _answer_approval(client, event.data["approval"])
                elif event.type == REPLY_FAILED:
                    write("" if at_line_start else "\n")
                    print(f"error: {event.data['error']}", file=sys.stderr)
                    return 1
            write("" if at_line_start else "\n")
        return 0


KEY_ANSWERS: dict[str, ApprovalAnswer] = {
    "y": "once",
    "yes": "once",
    "a": "always",
    "always": "always",
    "p": "always_pattern",
    "pattern": "always_pattern",
    "n": "deny",
    "no": "deny",
    "deny": "deny",
}


NOT_OFFERED: dict[ApprovalAnswer, str] = {
    "always": "this action cannot be always allowed",
    "always_pattern": "no pattern can be offered for this action",
}


async def _answer_approval(client: AgentClient, approval: dict[str, Any]) -> None:
    """Show an Approval on the terminal and send the person's answer. No answer (end of input)
    is a denial: nothing runs without a yes."""
    print(describe_approval(approval["subject"]), file=sys.stderr)
    subject = approval["subject"]
    offered = offered_answers(subject)
    options = "  ".join(answer_keys(subject))
    answer: ApprovalAnswer | None = None
    while answer is None:
        print(f"{options}: ", end="", file=sys.stderr, flush=True)
        line = await asyncio.to_thread(sys.stdin.readline)
        if not line:
            print("(no answer: denied)", file=sys.stderr)
            answer = "deny"
            break
        answer = KEY_ANSWERS.get(line.strip().lower())
        if answer is not None and answer not in offered:
            print(NOT_OFFERED[answer], file=sys.stderr)
            answer = None
    try:
        await client.answer_approval(approval["id"], answer)
    except AgentError as exc:  # e.g. answered meanwhile from another CLI
        print(f"error: {exc}", file=sys.stderr)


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


def offered_answers(subject: dict[str, Any]) -> frozenset[ApprovalAnswer]:
    """The answers an Approval can take: the two "always" ones only if its subject carries the
    rule they would add."""
    offered: set[ApprovalAnswer] = {"once", "deny"}
    if subject.get("always_rule") is not None:
        offered.add("always")
    if subject.get("always_pattern_rule") is not None:
        offered.add("always_pattern")
    return frozenset(offered)


def answer_keys(subject: dict[str, Any]) -> list[str]:
    """The keys that answer an Approval, as shown to the person. `[a]` adds the exact action
    as a Permission; `[p]`, only when the Approval offers one, the subcommand pattern, written
    out so the person sees what will be added."""
    offered = offered_answers(subject)
    keys = ["[y] approve once"]
    if "always" in offered:
        keys.append("[a] always allow")
    if "always_pattern" in offered:
        keys.append(f"[p] always allow `{subject['always_pattern_rule']['pattern']}`")
    keys.append("[n] deny")
    return keys


def describe_approval(subject: dict[str, Any]) -> str:
    """What the person is asked to approve: a line, and the whole command for a multi-line
    `bash` command, which the summary line cuts short."""
    text = f"approval needed: {subject['summary']}"
    command = subject.get("arguments", {}).get("command")
    if subject.get("tool") == "bash" and isinstance(command, str) and "\n" in command.strip():
        text += "\n" + "".join(f"  {line}\n" for line in command.strip().splitlines()).rstrip()
    return text


def describe_result(data: dict[str, Any]) -> str:
    """The first few lines of a Tool result, indented under its call."""
    lines = data["text"].splitlines()
    if data["is_error"] and lines:
        lines[0] = f"error: {lines[0]}"
    shown = [line[:RESULT_LINE_WIDTH] for line in lines[:RESULT_LINES_SHOWN]]
    if len(lines) > RESULT_LINES_SHOWN:
        shown.append(f"... ({len(lines) - RESULT_LINES_SHOWN} more lines)")
    return "".join(f"  {line}\n" for line in shown)
