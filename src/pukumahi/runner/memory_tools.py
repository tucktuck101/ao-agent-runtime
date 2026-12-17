"""The Memory Tools: `remember`, `forget` (the only writers) and `read_memory`.

None of them goes through the Permission gate: they can only touch the Memory folder.
"""

from __future__ import annotations

from typing import Any

from pukumahi.data.memory import Memory, MemoryRejected
from pukumahi.harness.provider import ToolSpec
from pukumahi.harness.tools import Tool, ToolError, ToolOutput


def memory_tools(memory: Memory) -> list[Tool]:
    return [
        Tool(
            ToolSpec(
                "remember",
                "Save a fact to Memory so that you know it in future Threads. Write one short, "
                "self-contained sentence. Facts go in the index, which you see on every turn; "
                "give a `topic` for detail that is not worth showing every time (it is kept in "
                "a topic file that the index links to).",
                {
                    "type": "object",
                    "properties": {
                        "fact": {"type": "string", "description": "The fact to remember."},
                        "topic": {
                            "type": "string",
                            "description": "Optional topic file name, such as `work-projects`.",
                        },
                    },
                    "required": ["fact"],
                },
            ),
            lambda args: _call(_remember, memory, args),
            gated=False,
        ),
        Tool(
            ToolSpec(
                "forget",
                "Remove a fact from Memory. Give the fact, or enough of its words to identify "
                "exactly one stored fact.",
                {
                    "type": "object",
                    "properties": {
                        "fact": {"type": "string", "description": "The fact to forget."},
                    },
                    "required": ["fact"],
                },
            ),
            lambda args: _call(_forget, memory, args),
            gated=False,
        ),
        Tool(
            ToolSpec(
                "read_memory",
                "Read a Memory topic file linked from the index.",
                {
                    "type": "object",
                    "properties": {
                        "topic": {"type": "string", "description": "Topic name from the index."},
                    },
                    "required": ["topic"],
                },
            ),
            lambda args: _call(_read, memory, args),
            gated=False,
        ),
    ]


async def _call(run: Any, memory: Memory, arguments: dict[str, Any]) -> ToolOutput:
    try:
        return ToolOutput(await run(memory, arguments))
    except MemoryRejected as exc:
        raise ToolError(str(exc)) from None


def _string(arguments: dict[str, Any], name: str, *, required: bool = True) -> str | None:
    value = arguments.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise ToolError(f"missing or invalid argument: {name} must be a string")
    return value


async def _remember(memory: Memory, arguments: dict[str, Any]) -> str:
    fact = _string(arguments, "fact")
    topic = _string(arguments, "topic", required=False)
    assert fact is not None
    return await memory.remember(fact, topic)


async def _forget(memory: Memory, arguments: dict[str, Any]) -> str:
    fact = _string(arguments, "fact")
    assert fact is not None
    return await memory.forget(fact)


async def _read(memory: Memory, arguments: dict[str, Any]) -> str:
    topic = _string(arguments, "topic")
    assert topic is not None
    return await memory.read_topic(topic)
