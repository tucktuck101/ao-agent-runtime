"""Tools as the agent loop sees them: a registry of named, schema-described actions and the
gate that decides whether a call may run.

Modelled on Pi's tool pipeline (look up -> `beforeToolCall` -> execute -> result): the gate is
the single hook between "the model asked" and "it ran". The harness knows nothing about what
the tools do or what the gate checks; the Agent supplies both.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any

from pukumahi.harness.messages import ToolCall
from pukumahi.harness.provider import ToolSpec


class ToolError(Exception):
    """A call that cannot succeed (bad arguments, missing file, ...). The message goes to the
    model as an error result so it can correct itself; it never aborts the Run."""


@dataclass(frozen=True)
class ToolOutput:
    text: str
    is_error: bool = False


@dataclass(frozen=True)
class Tool:
    """A Tool: its definition for the model, how to run it, and whether it goes through the
    Permission gate. `execute` gets the model's arguments unvalidated (raise `ToolError`)."""

    spec: ToolSpec
    execute: Callable[[dict[str, Any]], Awaitable[ToolOutput]]
    gated: bool = True  # Memory and Task tools are registered with gated=False


class ToolRegistry:
    def __init__(self, tools: Iterable[Tool] = ()) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: Tool) -> None:
        if tool.spec.name in self._tools:
            raise ValueError(f"tool already registered: {tool.spec.name}")
        self._tools[tool.spec.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def specs(self) -> tuple[ToolSpec, ...]:
        return tuple(t.spec for t in self._tools.values())


@dataclass(frozen=True)
class Allow:
    """Run the call."""


@dataclass(frozen=True)
class Block:
    """Do not run the call; the model gets `reason` as an error result."""

    reason: str


Decision = Allow | Block

# Asked before every call to a gated Tool.
ToolGate = Callable[[ToolCall, Tool], Awaitable[Decision]]
