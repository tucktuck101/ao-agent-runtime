"""A scripted fake provider: same interface as a real one, no network, no model.

Used by every test, and by the container smoke test (`PUKUMAHI_PROVIDER=fake`).
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pukumahi.harness.messages import (
    AssistantMessage,
    TextBlock,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)
from pukumahi.harness.provider import Context, Done, ProviderEvent, TextDelta


@dataclass
class Reply:
    """Reply with `text`, streamed word by word. If `gate` is given, wait for it before replying."""

    text: str
    gate: asyncio.Event | None = None


@dataclass
class Fail:
    """End the stream with a model error."""

    error: str


@dataclass
class CallTool:
    """Ask for a Tool call, optionally preceded by `text`. With no `id` (None), one is made up
    that is unique within the script; any other value, even "", is sent as given."""

    name: str
    arguments: dict[str, object]
    id: str | None = None
    text: str = ""
    gate: asyncio.Event | None = None  # wait for it before answering


# A script step: a literal reply, a computed reply, or one of the dataclasses above.
Step = str | Reply | Fail | CallTool | Callable[[Context], str]


def echo(context: Context) -> str:
    """Default reply for the container smoke test: repeats the last thing the person said."""
    for message in reversed(context.messages):
        if isinstance(message, UserMessage):
            return f"fake reply to: {message.text}"
    return "fake reply"


def _chunks(text: str) -> list[str]:
    return re.findall(r"\S+\s*|\s+", text)


class ScriptExhausted(AssertionError):
    pass


class ScriptedProvider:
    """Plays `script` one step per model call, then `fallback` (if any) for later calls.

    `calls` records the (model, context) of every call, so tests can assert on what the
    Agent sent to the model.
    """

    def __init__(
        self,
        script: Iterable[Step] = (),
        fallback: Callable[[Context], str] | None = None,
    ) -> None:
        self._script: deque[Step] = deque(script)
        self._fallback = fallback
        self.calls: list[tuple[str, Context]] = []

    def add(self, *steps: Step) -> None:
        self._script.extend(steps)

    async def stream(self, model: str, context: Context) -> AsyncIterator[ProviderEvent]:
        self.calls.append((model, context))
        step = self._next(context)
        if isinstance(step, Fail):
            yield Done(AssistantMessage(content=(), stop_reason="error", error=step.error))
            return
        if isinstance(step, CallTool):
            if step.gate is not None:
                await step.gate.wait()
            call = ToolCall(
                id=step.id if step.id is not None else f"call_{len(self.calls)}",
                name=step.name,
                arguments=dict(step.arguments),
            )
            blocks: tuple[TextBlock | ToolCall, ...] = (
                (TextBlock(step.text),) if step.text else ()
            ) + (call,)
            for chunk in _chunks(step.text):
                await asyncio.sleep(0)
                yield TextDelta(chunk)
            yield Done(AssistantMessage(content=blocks, stop_reason="tool_use"))
            return
        if isinstance(step, Reply):
            if step.gate is not None:
                await step.gate.wait()
            text = step.text
        elif isinstance(step, str):
            text = step
        else:
            text = step(context)
        for chunk in _chunks(text):
            await asyncio.sleep(0)
            yield TextDelta(chunk)
        yield Done(AssistantMessage(content=(TextBlock(text),), stop_reason="stop"))

    def _next(self, context: Context) -> Step:
        if self._script:
            return self._script.popleft()
        if self._fallback is not None:
            return self._fallback
        raise ScriptExhausted(f"no scripted step left for model call #{len(self.calls)}")


class RuleProvider:
    """A provider scripted by a JSON file of rules, for end-to-end runs where the Agent is a
    separate process (the container: `PUKUMAHI_FAKE_SCRIPT`). The file is reread on every
    call, so it can change while the Agent runs; a missing file means no rules.

    The file is a list; the first rule whose conditions all hold decides the model's answer,
    and a call no rule matches gets the `echo` reply. Conditions (all optional):
      - `user`: regex searched in the latest message from the person;
      - `system`: regex searched in the system prompt (e.g. to see what Memory told the model);
      - `after`: how many Tool results follow that message (default: any).
    Answer (one of): `reply` (text), `call` (`{"name", "arguments"}`, with optional `text`
    before it) or `fail` (a model error). `{result}` in a text stands for the latest Tool result.
    """

    def __init__(self, script: Path) -> None:
        self._script = script

    async def stream(self, model: str, context: Context) -> AsyncIterator[ProviderEvent]:
        try:
            step = self._answer(context)
        except (OSError, ValueError, KeyError, TypeError) as e:
            step = Fail(f"{self._script}: unusable script: {e}")
        async for event in ScriptedProvider([step]).stream(model, context):
            yield event

    def _answer(self, context: Context) -> Step:
        try:
            rules: list[dict[str, Any]] = json.loads(self._script.read_text())
        except FileNotFoundError:
            return echo
        after = 0
        user = ""
        result = ""
        for message in reversed(context.messages):
            if isinstance(message, UserMessage):
                user = message.text
                break
            if isinstance(message, ToolResultMessage):
                after += 1
                result = result or message.text
        for rule in rules:
            if "user" in rule and not re.search(rule["user"], user):
                continue
            if "system" in rule and not re.search(rule["system"], context.system_prompt):
                continue
            if "after" in rule and rule["after"] != after:
                continue
            if "fail" in rule:
                return Fail(rule["fail"])
            if "call" in rule:
                call = rule["call"]
                text = rule.get("text", "").replace("{result}", result)
                return CallTool(
                    call["name"], call["arguments"], id=f"call_{uuid.uuid4().hex[:8]}", text=text
                )
            return str(rule["reply"]).replace("{result}", result)
        return echo
