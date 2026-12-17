"""The provider interface (ADR-0004): how the harness talks to a model.

Modelled on Pi's pi-ai: a provider turns a `Context` into a stream of events that ends with
exactly one `Done` carrying the complete assistant message. Providers never raise for model
or API failures; they end the stream with `Done` whose message has `stop_reason="error"`.
Cancellation (`asyncio.CancelledError`) propagates as usual.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

from pukumahi.harness.messages import AssistantMessage, Message


@dataclass(frozen=True)
class ToolSpec:
    """A Tool as the model sees it: name, description and a JSON Schema for its arguments."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class Context:
    """Everything one model call sees."""

    system_prompt: str
    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...] = ()


@dataclass(frozen=True)
class TextDelta:
    """A piece of reply text, in order."""

    text: str


@dataclass(frozen=True)
class Done:
    """Terminal event: the complete assistant message (check `stop_reason`)."""

    message: AssistantMessage


ProviderEvent = TextDelta | Done


class Provider(Protocol):
    def stream(self, model: str, context: Context) -> AsyncIterator[ProviderEvent]: ...
