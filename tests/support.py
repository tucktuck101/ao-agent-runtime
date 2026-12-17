"""Test harness: a real Agent in-process, driven through its client API.

Use the `harness` fixture (see conftest.py). It starts an Agent with a real SQLite file in a
temp dir, a temp workspace, a `ScriptedProvider` and a `ManualClock`. `restart()` stops the
Agent and starts a new one on the same SQLite file.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from pukumahi import cli
from pukumahi.agent import Agent
from pukumahi.client import AgentClient
from pukumahi.config import AgentConfigFile
from pukumahi.data.sqlite import SqliteStorage
from pukumahi.harness.clock import ManualClock
from pukumahi.harness.providers.fake import ScriptedProvider


@dataclass(frozen=True)
class CliResult:
    code: int
    stdout: str
    stderr: str


class AgentHarness:
    def __init__(self, root: Path) -> None:
        self.db_path = root / "data" / "pukumahi.db"
        self.workspace = root / "workspace"
        self.memory_dir = root / "memory"
        self.provider = ScriptedProvider()
        self.clock = ManualClock()
        self.agent_yaml = root / "agent.yaml"
        self._agent_fields: dict[str, str] = {}
        self.write_agent_yaml(name="Testy", system_prompt="You are a test agent.", model="m1")
        self._agent: Agent | None = None
        self._client: AgentClient | None = None

    @property
    def agent(self) -> Agent:
        assert self._agent is not None, "Agent is not running"
        return self._agent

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
        )
        await self._agent.start()
        self._client = AgentClient(self._agent.url)

    async def stop(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
        if self._agent is not None:
            await self._agent.stop()
            self._agent = None

    async def restart(self) -> None:
        await self.stop()
        await self.start()

    async def cli(self, *args: str) -> CliResult:
        """Run the `pukumahi` command line against the running Agent."""
        argv = ["--url", self.agent.url, *args]
        out, err = io.StringIO(), io.StringIO()

        def run() -> int:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                return cli.main(argv)

        code = await asyncio.to_thread(run)
        return CliResult(code, out.getvalue(), err.getvalue())


async def eventually(check: Callable[[], bool]) -> None:
    """Wait until `check()` is true (the per-test timeout bounds the wait)."""
    while not check():  # noqa: ASYNC110 - polling real subprocess/file state, no event to await
        await asyncio.sleep(0.01)
