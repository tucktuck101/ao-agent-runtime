"""Test harness: a real Agent in-process, driven through its client API.

Use the `harness` fixture (see conftest.py). It starts an Agent with a real SQLite file in a
temp dir, a temp workspace, a `ScriptedProvider` and a `ManualClock`. `restart()` stops the
Agent and starts a new one on the same SQLite file.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import re
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from pukumahi import cli
from pukumahi.api import ApiServer
from pukumahi.client import AgentClient, ReplyResult
from pukumahi.data.sqlite import SqliteStorage
from pukumahi.data.storage import WorkItem
from pukumahi.harness.agent import Agent
from pukumahi.harness.agent_config import AgentConfigFile
from pukumahi.harness.clock import ManualClock
from pukumahi.harness.events import Event
from pukumahi.harness.messages import ToolCall
from pukumahi.harness.providers.fake import ScriptedProvider
from pukumahi.harness.tool_user import ToolUser
from pukumahi.harness.tools import Allow, Decision, Tool

# Tests run as a normal user, where the Tool user is not applied (see `ToolUser`).
TOOL_USER = ToolUser()


@dataclass(frozen=True)
class CliResult:
    code: int
    stdout: str
    stderr: str


async def _trust_everything(item: WorkItem, call: ToolCall, tool: Tool) -> Decision:
    return Allow()


class AgentHarness:
    """By default the Agent trusts every Tool call (its gate allows all), so tests of other
    behaviour need no Approvals. A test of Approvals and Permissions calls
    `require_approvals()` first: then the real gate checks `harness.permissions_path`, which
    starts as it ships: nothing allowed."""

    def __init__(self, root: Path) -> None:
        self.db_path = root / "data" / "pukumahi.db"
        self.workspace = root / "workspace"
        self.permissions_path = root / "config" / "permissions.yaml"
        self._trusting = True
        self.memory_dir = root / "memory"
        self.provider = ScriptedProvider()
        self.clock = ManualClock()
        # The Mac's local zone as the Agent sees it; set another before `restart()` to change it.
        self.timezone = ZoneInfo("Pacific/Auckland")
        self.agent_yaml = root / "agent.yaml"
        self._agent_fields: dict[str, str] = {}
        self.write_agent_yaml(name="Testy", system_prompt="You are a test agent.", model="m1")
        self._agent: Agent | None = None
        self._server: ApiServer | None = None
        self._port = 0  # fixed after the first start, so a restarted Agent keeps its address
        self._client: AgentClient | None = None
        self._extra_clients: list[AgentClient] = []

    @property
    def agent(self) -> Agent:
        assert self._agent is not None, "Agent is not running"
        return self._agent

    @property
    def url(self) -> str:
        assert self._server is not None, "Agent is not running"
        return self._server.url

    @property
    def client(self) -> AgentClient:
        assert self._client is not None, "Agent is not running"
        return self._client

    def write_agent_yaml(self, **fields: str) -> None:
        """Rewrite `agent.yaml`, keeping the fields not given. The Agent applies it live."""
        self._agent_fields.update(fields)
        self.agent_yaml.write_text(yaml.safe_dump(self._agent_fields))

    async def start(self) -> None:
        assert self._agent is None, "Agent is already running"
        self._agent = Agent(
            storage=await SqliteStorage.open(self.db_path),
            provider=self.provider,
            clock=self.clock,
            workspace=self.workspace,
            memory_dir=self.memory_dir,
            config=AgentConfigFile.load(self.agent_yaml),
            permissions_path=self.permissions_path,
            timezone=self.timezone,
            tool_user=TOOL_USER,
        )
        if self._trusting:
            self._agent.gate = _trust_everything
        self._server = ApiServer(self._agent, port=self._port)
        await self._server.start()
        await self._agent.start()
        self._port = self._server.port
        self._client = AgentClient(self.url)

    def require_approvals(self) -> None:
        """Make the Agent use its real Permission gate (also after `restart()`)."""
        self._trusting = False
        self.agent.gate = self.agent.approvals.gate

    def write_permissions(self, text: str) -> None:
        """Replace `permissions.yaml`, as the person editing it would."""
        self.permissions_path.parent.mkdir(parents=True, exist_ok=True)
        self.permissions_path.write_text(text)

    def connect(self) -> AgentClient:
        """Another client of the running Agent: a second open CLI."""
        client = AgentClient(self.url)
        self._extra_clients.append(client)
        return client

    async def stop(self) -> None:
        for extra in self._extra_clients:
            await extra.close()
        self._extra_clients.clear()
        if self._client is not None:
            await self._client.close()
            self._client = None
        if self._server is not None:
            await self._server.stop()
            self._server = None
        if self._agent is not None:
            await self._agent.stop()
            self._agent = None

    async def restart(self) -> None:
        await self.stop()
        await self.start()

    async def elapsing[T](self, work: Coroutine[Any, Any, T]) -> T:
        """Run `work` while time keeps passing: the clock jumps ahead, over and over, so every
        retry wait of failing work is over at once. For tests that are not about the waits."""
        task = asyncio.ensure_future(work)
        while not task.done():
            await self.clock.advance(3600)
            await asyncio.sleep(0.01)
        return task.result()

    async def cli(self, *args: str, stdin: str = "") -> CliResult:
        """Run the `pukumahi` command line against the running Agent; `stdin` is what the
        person types."""
        argv = ["--url", self.url, *args]
        out, err = io.StringIO(), io.StringIO()

        def run() -> int:
            real_stdin = sys.stdin
            sys.stdin = io.StringIO(stdin)
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    return cli.main(argv)
            finally:
                sys.stdin = real_stdin

        code = await asyncio.to_thread(run)
        return CliResult(code, out.getvalue(), err.getvalue())


async def send_approving(
    harness: AgentHarness, text: str, thread_id: str | None = None
) -> ReplyResult:
    """Send `text` as a person who approves, once, every Approval the Run asks for."""

    async def say_yes() -> None:
        while True:
            for approval in await harness.client.list_approvals():
                await harness.client.answer_approval(approval.id, "once")
            await asyncio.sleep(0.01)

    approver = asyncio.ensure_future(say_yes())
    try:
        return await harness.client.send(text, thread_id)
    finally:
        approver.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await approver


async def take(
    events: AsyncIterator[Event],
    count: int,
    *,
    types: set[str] | None = None,
    within: float = 5,
) -> list[Event]:
    """The next `count` events (of the given `types`) from a stream; fails rather than hangs."""

    async def collect() -> list[Event]:
        taken: list[Event] = []
        while len(taken) < count:
            event = await anext(events)
            if types is None or event.type in types:
                taken.append(event)
        return taken

    return await asyncio.wait_for(collect(), within)


def configured_prompt(system_prompt: str) -> str:
    """The `agent.yaml` part of a system prompt the model received (the Agent appends its
    Memory and Time sections after it)."""
    return re.split(r"\n\n# (?:Memory|Time)\n", system_prompt, maxsplit=1)[0]


async def eventually(condition: Callable[[], bool | Awaitable[bool]], *, within: float = 5) -> None:
    """Wait (in real time) until `condition()` holds, e.g. for a live event to be handled."""

    async def poll() -> None:
        while True:
            holds = condition()
            if (await holds) if isinstance(holds, Awaitable) else holds:
                return
            await asyncio.sleep(0.01)

    try:
        await asyncio.wait_for(poll(), within)
    except TimeoutError:
        raise AssertionError("condition not met in time") from None
