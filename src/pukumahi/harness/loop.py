"""The agent loop: drive the model and its Tools for one Thread until the model finishes.

One turn = one model call plus the Tool calls it asked for. Turns repeat until a model reply
asks for no Tools. Every assistant message and Tool result is handed to the observer to be
persisted the moment it exists, so the transcript in storage is always the loop's state:

- The model request is rebuilt on every turn (`settings()` is read each time), so config
  changes apply live.
- The loop starts by running any Tool calls at the tail of `history` that have no result yet,
  so a Run can be resumed from its persisted steps (restart, or an Approval answered later).
- The gate may park a call (`RunParked`: the Run waits for an Approval; nothing is recorded for
  the call) or deny it with `end_run` (`RunEnded`, after the error result is recorded).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from pukumahi.harness.messages import (
    AssistantBlock,
    AssistantMessage,
    Message,
    ToolCall,
    ToolResultMessage,
)
from pukumahi.harness.provider import Context, Done, Provider, TextDelta
from pukumahi.harness.tools import (
    Block,
    Decision,
    Park,
    RunEnded,
    RunParked,
    Tool,
    ToolError,
    ToolGate,
    ToolOutput,
    ToolRegistry,
)

log = logging.getLogger(__name__)


class ModelError(Exception):
    """The provider ended the stream with an error."""


@dataclass(frozen=True)
class ModelChoice:
    model: str
    system_prompt: str


class LoopObserver(Protocol):
    async def message(self, message: Message) -> None:
        """Persist an assistant message or Tool result. Called once per message, in order,
        before the loop acts on it."""
        ...

    async def text_delta(self, delta: TextDelta) -> None: ...

    async def tool_started(self, call: ToolCall) -> None: ...

    async def tool_finished(self, call: ToolCall, result: ToolResultMessage) -> None:
        """Called after the result was passed to `message`."""
        ...


async def run_agent_loop(
    provider: Provider,
    settings: Callable[[], ModelChoice],
    tools: ToolRegistry,
    gate: ToolGate,
    history: Sequence[Message],
    observer: LoopObserver,
) -> AssistantMessage:
    """Run turns over `history` and return the model's final reply (it asked for no Tools).
    New messages go to `observer.message`, not into `history`. Raises `ModelError`,
    `RunParked` and `RunEnded`."""
    messages = list(history)
    calls = _unanswered_calls(messages)
    while True:
        for call in calls:
            tool = tools.get(call.name)
            decision = None
            if tool is not None and (tool.gated or tool.confirm is not None):
                decision = await gate(call, tool)
            if isinstance(decision, Park):
                raise RunParked(decision.approval_id)
            await observer.tool_started(call)
            result = await _run_tool(call, tool, decision)
            await observer.message(result)
            messages.append(result)
            await observer.tool_finished(call, result)
            if isinstance(decision, Block) and decision.end_run:
                raise RunEnded(decision.reason)
        choice = settings()
        context = Context(choice.system_prompt, _results_after_their_calls(messages), tools.specs())
        reply = _with_unique_call_ids(
            await _call_model(provider, choice.model, context, observer), messages
        )
        await observer.message(reply)
        messages.append(reply)
        calls = reply.tool_calls
        if not calls:
            return reply


async def _call_model(
    provider: Provider, model: str, context: Context, observer: LoopObserver
) -> AssistantMessage:
    final: AssistantMessage | None = None
    async for event in provider.stream(model, context):
        if isinstance(event, TextDelta):
            await observer.text_delta(event)
        elif isinstance(event, Done):
            final = event.message
    if final is None:
        raise ModelError("provider stream ended without a Done event")
    if final.stop_reason == "error":
        raise ModelError(final.error or "model call failed")
    return final


def _with_unique_call_ids(reply: AssistantMessage, history: Sequence[Message]) -> AssistantMessage:
    """Give every Tool call an id no earlier call in the transcript (or earlier in this reply)
    has. A model or provider may send none or repeat one; results, Approvals and resuming all
    identify a call by its id, so a repeated id would let one stand in for another."""
    used = {c.id for m in history if isinstance(m, AssistantMessage) for c in m.tool_calls}
    content: list[AssistantBlock] = []
    for block in reply.content:
        if isinstance(block, ToolCall):
            if not block.id or block.id in used:
                block = replace(block, id=_fresh_id(used))
            used.add(block.id)
        content.append(block)
    return replace(reply, content=tuple(content))


def _fresh_id(used: set[str]) -> str:
    number = len(used) + 1
    while f"call_{number}" in used:
        number += 1
    return f"call_{number}"


def _unanswered_calls(messages: Sequence[Message]) -> tuple[ToolCall, ...]:
    """Tool calls of the last assistant message that no Tool result answers yet. The person
    may have written since that message (while the call waited for an Approval), so what
    follows it does not matter."""
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolResultMessage)}
    for message in reversed(messages):
        if isinstance(message, AssistantMessage):
            return tuple(c for c in message.tool_calls if c.id not in answered)
    return ()


def _results_after_their_calls(messages: Sequence[Message]) -> tuple[Message, ...]:
    """The transcript as the model must see it: each Tool result directly after the assistant
    message that made the call, even if the person wrote in between (a result is stored when
    the call finishes, which can be after a later message of the person's)."""
    results = {m.tool_call_id: m for m in messages if isinstance(m, ToolResultMessage)}
    ordered: list[Message] = []
    for message in messages:
        if isinstance(message, ToolResultMessage):
            continue
        ordered.append(message)
        if isinstance(message, AssistantMessage):
            ordered.extend(results[c.id] for c in message.tool_calls if c.id in results)
    return tuple(ordered)


async def _run_tool(
    call: ToolCall, tool: Tool | None, decision: Decision | None
) -> ToolResultMessage:
    if tool is None:
        output = ToolOutput(f"Unknown tool: {call.name}", is_error=True)
    elif isinstance(decision, Block):
        output = ToolOutput(decision.reason, is_error=True)
    else:
        try:
            output = await tool.execute(call.arguments)
        except ToolError as exc:
            output = ToolOutput(str(exc), is_error=True)
        except Exception as exc:
            log.exception("tool %s failed", call.name)
            output = ToolOutput(f"{type(exc).__name__}: {exc}", is_error=True)
    return ToolResultMessage(call.id, call.name, output.text, output.is_error)
