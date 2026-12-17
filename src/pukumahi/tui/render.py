"""Turning stored messages into text and widgets. Presentation only."""

from __future__ import annotations

import json
from datetime import datetime

from textual.widgets import Collapsible, Markdown, Static

from pukumahi.harness.messages import (
    AssistantMessage,
    Message,
    TextBlock,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)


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


def clock_time(moment: datetime) -> str:
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def clip(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


class ToolCallView(Collapsible):
    """A Tool call, collapsed to one line; expanded it shows the arguments and the result."""

    DEFAULT_CSS = """
    ToolCallView { margin: 0 0 0 2; }
    ToolCallView.failed { color: $error; }
    """

    def __init__(self, call: ToolCall, result: ToolResultMessage | None) -> None:
        arguments = json.dumps(call.arguments, ensure_ascii=False)
        status = ""
        if result is None:
            status = " (no result yet)"
        elif result.is_error:
            status = " (failed)"
        super().__init__(
            Static(self._body(call, result), markup=False),
            title=f"{call.name}({clip(arguments, 60)}){status}",
            collapsed=True,
            classes="tool-call failed" if result is not None and result.is_error else "tool-call",
        )
        self.call_id = call.id

    @staticmethod
    def _body(call: ToolCall, result: ToolResultMessage | None) -> str:
        parts = [f"arguments: {json.dumps(call.arguments, indent=2, ensure_ascii=False)}"]
        if result is not None:
            parts.append(f"result:\n{result.text}")
        return "\n".join(parts)


def message_widgets(
    message: Message, results: dict[str, ToolResultMessage]
) -> list[Static | Markdown | ToolCallView]:
    """Widgets for one stored message. `results` maps Tool call ids to their results anywhere
    in the Thread; a result is shown under its call, never on its own."""
    match message:
        case UserMessage(text):
            return [Static(text, markup=False, classes="message user")]
        case AssistantMessage():
            widgets: list[Static | Markdown | ToolCallView] = []
            for block in message.content:
                if isinstance(block, TextBlock):
                    if block.text:
                        widgets.append(Markdown(block.text, classes="message assistant"))
                else:
                    widgets.append(ToolCallView(block, results.get(block.id)))
            if message.error:
                widgets.append(Static(f"error: {message.error}", markup=False, classes="error"))
            return widgets
        case ToolResultMessage():
            return []
