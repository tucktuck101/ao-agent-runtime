"""OpenRouter adapter: the official `openai` SDK against OpenRouter's OpenAI-compatible API."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import openai
from openai import AsyncOpenAI
from openai.types.chat import (
    ChatCompletionMessageParam,
    ChatCompletionToolParam,
)

from pukumahi.harness.messages import (
    AssistantMessage,
    StopReason,
    TextBlock,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)
from pukumahi.harness.messages import Message as HarnessMessage
from pukumahi.harness.provider import Context, Done, ProviderEvent, TextDelta, ToolSpec

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

_FINISH_REASONS: dict[str, StopReason] = {
    "stop": "stop",
    "length": "length",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
}


class OpenRouterProvider:
    def __init__(self, api_key: str, base_url: str = OPENROUTER_BASE_URL) -> None:
        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url)

    async def stream(self, model: str, context: Context) -> AsyncIterator[ProviderEvent]:
        text_parts: list[str] = []
        pending_calls: dict[int, dict[str, str]] = {}
        stop_reason: StopReason = "stop"
        try:
            kwargs: dict[str, Any] = {}
            if context.tools:
                kwargs["tools"] = [_tool_param(t) for t in context.tools]
            response = await self._client.chat.completions.create(
                model=model, messages=_messages(context), stream=True, **kwargs
            )
            async for chunk in response:
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                if choice.delta.content:
                    text_parts.append(choice.delta.content)
                    yield TextDelta(choice.delta.content)
                for tc in choice.delta.tool_calls or []:
                    slot = pending_calls.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                    slot["id"] += tc.id or ""
                    if tc.function:
                        slot["name"] += tc.function.name or ""
                        slot["args"] += tc.function.arguments or ""
                if choice.finish_reason:
                    if choice.finish_reason == "content_filter":
                        raise openai.OpenAIError(
                            "response blocked by the provider's content filter"
                        )
                    stop_reason = _FINISH_REASONS.get(choice.finish_reason, "stop")
            calls = tuple(
                ToolCall(
                    id=slot["id"],
                    name=slot["name"],
                    arguments=json.loads(slot["args"] or "{}"),
                )
                for _, slot in sorted(pending_calls.items())
            )
        except (openai.OpenAIError, json.JSONDecodeError) as exc:
            yield Done(AssistantMessage(content=(), stop_reason="error", error=str(exc)))
            return
        blocks: tuple[TextBlock | ToolCall, ...] = (
            (TextBlock("".join(text_parts)),) if text_parts else ()
        ) + calls
        yield Done(AssistantMessage(content=blocks, stop_reason=stop_reason))


def _tool_param(tool: ToolSpec) -> ChatCompletionToolParam:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }


def _messages(context: Context) -> list[ChatCompletionMessageParam]:
    out: list[ChatCompletionMessageParam] = [{"role": "system", "content": context.system_prompt}]
    for message in context.messages:
        out.append(_message(message))
    return out


def _message(message: HarnessMessage) -> ChatCompletionMessageParam:
    if isinstance(message, UserMessage):
        return {"role": "user", "content": message.text}
    if isinstance(message, ToolResultMessage):
        return {"role": "tool", "tool_call_id": message.tool_call_id, "content": message.text}
    assistant: dict[str, Any] = {"role": "assistant", "content": message.text or None}
    if message.tool_calls:
        assistant["tool_calls"] = [
            {
                "id": c.id,
                "type": "function",
                "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
            }
            for c in message.tool_calls
        ]
    return assistant  # type: ignore[return-value]
