"""The agent loop: drive the provider for one Thread until the model finishes.

Currently one model call per turn. Tool execution (repeat until the model stops asking for
Tools) is added here by the Tools ticket.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from pukumahi.harness.messages import AssistantMessage
from pukumahi.harness.provider import Context, Done, Provider, TextDelta


class ModelError(Exception):
    """The provider ended the stream with an error."""


async def run_agent_loop(
    provider: Provider,
    model: str,
    context: Context,
    on_delta: Callable[[TextDelta], Awaitable[None]],
) -> AssistantMessage:
    """Call the model, forwarding each text delta, and return the complete reply."""
    final: AssistantMessage | None = None
    async for event in provider.stream(model, context):
        if isinstance(event, TextDelta):
            await on_delta(event)
        elif isinstance(event, Done):
            final = event.message
    if final is None:
        raise ModelError("provider stream ended without a Done event")
    if final.stop_reason == "error":
        raise ModelError(final.error or "model call failed")
    return final
