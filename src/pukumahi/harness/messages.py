"""The harness's own message types (ADR-0004), modelled on Pi's pi-ai messages.

A conversation is a sequence of `Message`s: what the person said, what the model said
(text and Tool calls) and what Tools returned. The types are frozen and JSON-serialisable
through `message_to_dict` / `message_from_dict`, which storage and the client API share.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, cast

StopReason = Literal["stop", "length", "tool_use", "error"]


@dataclass(frozen=True)
class TextBlock:
    text: str


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


AssistantBlock = TextBlock | ToolCall


@dataclass(frozen=True)
class UserMessage:
    text: str


@dataclass(frozen=True)
class AssistantMessage:
    content: tuple[AssistantBlock, ...]
    stop_reason: StopReason = "stop"
    error: str | None = None

    @property
    def text(self) -> str:
        return "".join(b.text for b in self.content if isinstance(b, TextBlock))

    @property
    def tool_calls(self) -> tuple[ToolCall, ...]:
        return tuple(b for b in self.content if isinstance(b, ToolCall))


@dataclass(frozen=True)
class ToolResultMessage:
    tool_call_id: str
    tool_name: str
    text: str
    is_error: bool = False


Message = UserMessage | AssistantMessage | ToolResultMessage


def preview(message: Message) -> str:
    """One line describing a message, for the Inbox and Notifications."""
    match message:
        case UserMessage(text):
            text = f"you: {text}"
        case AssistantMessage():
            text = message.text or "".join(f"[{c.name}]" for c in message.tool_calls)
            text = text or (message.error or "")
        case ToolResultMessage():
            text = f"[{message.tool_name}] {message.text}"
    return " ".join(text.split())


def message_to_dict(message: Message) -> dict[str, Any]:
    match message:
        case UserMessage():
            return {"role": "user", "text": message.text}
        case AssistantMessage():
            return {
                "role": "assistant",
                "content": [_block_to_dict(b) for b in message.content],
                "stop_reason": message.stop_reason,
                "error": message.error,
            }
        case ToolResultMessage():
            return {
                "role": "tool_result",
                "tool_call_id": message.tool_call_id,
                "tool_name": message.tool_name,
                "text": message.text,
                "is_error": message.is_error,
            }


def message_from_dict(data: dict[str, Any]) -> Message:
    role = data["role"]
    if role == "user":
        return UserMessage(text=data["text"])
    if role == "assistant":
        return AssistantMessage(
            content=tuple(_block_from_dict(b) for b in data["content"]),
            stop_reason=cast(StopReason, data["stop_reason"]),
            error=data["error"],
        )
    if role == "tool_result":
        return ToolResultMessage(
            tool_call_id=data["tool_call_id"],
            tool_name=data["tool_name"],
            text=data["text"],
            is_error=data["is_error"],
        )
    raise ValueError(f"unknown message role: {role!r}")


def _block_to_dict(block: AssistantBlock) -> dict[str, Any]:
    if isinstance(block, TextBlock):
        return {"type": "text", "text": block.text}
    return {"type": "tool_call", "id": block.id, "name": block.name, "arguments": block.arguments}


def _block_from_dict(data: dict[str, Any]) -> AssistantBlock:
    if data["type"] == "text":
        return TextBlock(text=data["text"])
    if data["type"] == "tool_call":
        return ToolCall(id=data["id"], name=data["name"], arguments=data["arguments"])
    raise ValueError(f"unknown block type: {data['type']!r}")
