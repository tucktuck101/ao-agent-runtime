"""A scripted fake provider: same interface as a real one, no network, no model.

Used by every test, and by the container smoke test (`PUKUMAHI_PROVIDER=fake`).
"""

from __future__ import annotations

import asyncio
import re
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass

from pukumahi.harness.messages import AssistantMessage, TextBlock, ToolCall, UserMessage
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
    """Ask for a Tool call, optionally preceded by `text`. Without an `id`, one is made up
    that is unique within the script."""

    name: str
    arguments: dict[str, object]
    id: str | None = None
    text: str = ""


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
            call = ToolCall(
                id=step.id or f"call_{len(self.calls)}",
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
