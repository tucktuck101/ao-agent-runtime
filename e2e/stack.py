"""A real Agent in a container on Colima, and the Mac-side folders it mounts.

`Stack` is one compose project: the production `Dockerfile` and `compose.yaml` plus
`e2e/compose.e2e.yaml` (a stand-in `gh`, no network), with the fake provider reading its rules
from `config/fake-script.json` (see `RuleProvider`). Tests drive it the way a person does: the
`pukumahi` command line, the client API and the folders on the Mac.

Time: the Agent runs on a `FastForwardClock` (`PUKUMAHI_FAST_FORWARD=1`, written to `.env` below;
the Agent refuses it unless the provider is fake). It ticks in real time, and
`client.advance_clock(seconds)` jumps it ahead at once, so a test never waits for a cron firing
or a retry backoff: advance by the hour to fire an hourly Schedule, by the announced `retry_in`
to end a retry wait. Advance only after the thing that waits exists (the Schedule is created;
the `reply.retrying` event has arrived), or the wait is measured from the already-moved clock.
Jumps live in the Agent's memory: after `restart()` or `kill()` it is on real time again.
`send_until_failed` does the retry case; scenarios for ticket #17 (a Run Approval answered in
the TUI) create the Schedule, `await client.advance_clock(3600)`, and wait for the Approval.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from pukumahi.client import AgentClient
from pukumahi.data.storage import Approval
from pukumahi.harness.events import MESSAGE_OUT, REPLY_RETRYING, Event

REPO = Path(__file__).resolve().parent.parent
FAKE_TOKEN = "fake-token-for-e2e"
# `PUKUMAHI_E2E_NAME` and `PUKUMAHI_E2E_PORT` let two checkouts run `make e2e` side by side: each
# needs its own compose projects, image tag and ports.
E2E_NAME = os.environ.get("PUKUMAHI_E2E_NAME", "pukumahi-e2e")  # image tag and project name
E2E_PORT = int(os.environ.get("PUKUMAHI_E2E_PORT", "18766"))


@dataclass
class Stack:
    name: str  # compose project name
    port: int  # published on 127.0.0.1
    home: Path = field(init=False)

    def __post_init__(self) -> None:
        # Colima shares only $HOME into its VM, so the Mac-side folders must live under it.
        self.home = Path(tempfile.mkdtemp(prefix=f".{self.name}.", dir=Path.home()))
        self._init_home()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def workspace(self) -> Path:
        return self.home / "workspace"

    @property
    def memory(self) -> Path:
        return self.home / "memory"

    @property
    def config(self) -> Path:
        return self.home / "config"

    def _init_home(self) -> None:
        env = {**_environ(), "PUKUMAHI_HOME": str(self.home)}
        subprocess.run(
            [REPO / "scripts" / "init-home.sh"], env=env, check=True, capture_output=True
        )
        with (self.home / ".env").open("a") as dotenv:
            dotenv.write(
                "PUKUMAHI_PROVIDER=fake\n"
                "PUKUMAHI_FAST_FORWARD=1\n"
                "PUKUMAHI_FAKE_SCRIPT=/srv/pukumahi/config/fake-script.json\n"
                f"GITHUB_TOKEN={FAKE_TOKEN}\n"
            )

    # -- the container ---------------------------------------------------------------------

    def compose(
        self, *args: str, check: bool = True, timeout: float = 300, stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        env = {
            **_environ(),
            "PUKUMAHI_HOME": str(self.home),
            "PUKUMAHI_PORT": str(self.port),
            "COMPOSE_PROJECT_NAME": self.name,
            "COMPOSE_FILE": "compose.yaml:e2e/compose.e2e.yaml",
            "PUKUMAHI_E2E_NAME": E2E_NAME,
        }
        return subprocess.run(
            ["docker", "compose", *args],
            cwd=REPO,
            env=env,
            input=stdin,
            check=check,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def up(self) -> None:
        """Build (cached) and start the Agent, returning once it is healthy."""
        self.compose("up", "--detach", "--build", "--wait", timeout=900)

    def restart(self) -> None:
        """What `docker compose restart` does: SIGTERM, then start again."""
        self.compose("restart", "agent")
        self.compose("up", "--detach", "--wait")

    def kill(self) -> None:
        """The Agent dies without warning (SIGKILL), then starts again."""
        self.compose("kill", "agent")
        self.compose("up", "--detach", "--wait")

    def exec(self, *command: str) -> str:
        return self.compose("exec", "-T", "agent", *command).stdout

    def inspect(self, template: str) -> str:
        container = self.compose("ps", "--quiet", "agent").stdout.strip()
        out = subprocess.run(
            ["docker", "inspect", "--format", template, container],
            check=True,
            capture_output=True,
            text=True,
        )
        return out.stdout.strip()

    def logs(self) -> str:
        return self.compose("logs", "--no-color", "agent", check=False).stdout

    def down(self) -> None:
        self.compose("down", "--volumes", "--remove-orphans", check=False)

    def reset(self) -> None:
        """A new Agent with no state: stop it, forget its database, empty the Mac folders."""
        self.down()
        shutil.rmtree(self.home)
        self.home.mkdir()
        self._init_home()

    def destroy(self) -> None:
        self.down()
        shutil.rmtree(self.home, ignore_errors=True)

    # -- what the person does --------------------------------------------------------------

    def client(self) -> AgentClient:
        return AgentClient(self.url)

    def cli(self, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
        """Run `pukumahi` against this Agent; `stdin` is what the person types."""
        return subprocess.run(
            [sys.executable, "-m", "pukumahi", "--url", self.url, *args],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=300,
            cwd=REPO,
        )

    def write_script(self, rules: list[dict[str, Any]]) -> None:
        """Tell the fake model what to do (see `RuleProvider`)."""
        self.write_config("fake-script.json", json.dumps(rules))

    def write_permissions(self, text: str) -> None:
        self.write_config("permissions.yaml", text)

    def write_config(self, name: str, text: str) -> None:
        """Replace a file in `config/` and wait until the container sees all of it: a read
        just after a Mac-side write can briefly see the old size on the bind mount."""
        (self.config / name).write_text(text)

        def seen() -> bool:
            return self.exec("cat", f"/srv/pukumahi/config/{name}") == text

        deadline = 10.0
        while not seen():
            deadline -= 0.2
            assert deadline > 0, f"the container never saw the new {name}"
            time.sleep(0.2)


def _environ() -> dict[str, str]:
    return dict(os.environ)


async def eventually[T](
    check: Callable[[], Awaitable[T | None]], *, within: float = 60, what: str = "condition"
) -> T:
    """Wait (in real time) until the awaited `check()` returns something truthy, and return it."""

    async def poll() -> T:
        while True:
            found = await check()
            if found:
                return found
            await asyncio.sleep(0.25)

    try:
        return await asyncio.wait_for(poll(), within)
    except TimeoutError:
        raise AssertionError(f"{what} did not hold within {within}s") from None


async def eventually_now[T](
    check: Callable[[], T | None], *, within: float = 60, what: str = "condition"
) -> T:
    """`eventually` for a check that does not need to await."""

    async def awaited() -> T | None:
        return check()

    return await eventually(awaited, within=within, what=what)


async def new_approval(client: AgentClient, seen: set[str]) -> Approval | None:
    """The oldest pending Approval whose Thread is not in `seen`."""
    pending = [a for a in await client.list_approvals() if a.thread_id not in seen]
    return pending[0] if pending else None


async def clear_of_the_hour(margin: float = 240) -> None:
    """Wait out the last `margin` seconds before a top of the hour, in the Mac's zone (the one
    the Agent reads Schedules in). An hourly Schedule's firing is then not reached by real time
    while a scenario fast-forwards over the others, which would fire it twice."""
    local = datetime.now().astimezone()
    into_hour = local.minute * 60 + local.second
    if into_hour > 3600 - margin:
        await asyncio.sleep(3600 - into_hour + 1)


class Failure(NamedTuple):
    thread_id: str
    waits: list[float]  # the retry waits the Agent announced, which were fast-forwarded over
    notice: Event  # the `failed` Message out


async def send_until_failed(client: AgentClient, text: str) -> Failure:
    """Send a message the model fails on, and move the Agent's clock past each retry wait as it
    is announced until the work lands in the dead letter, as a failed Thread."""
    waits: list[float] = []
    async with client.events() as events:
        thread_id = (await client.send_message(text)).thread_id

        async def until_failed() -> Event:
            async for event in events:
                if event.thread_id != thread_id:
                    continue
                if event.type == REPLY_RETRYING:
                    waits.append(event.data["retry_in"])
                    await client.advance_clock(event.data["retry_in"])
                elif event.type == MESSAGE_OUT and event.data["kind"] == "failed":
                    return event
            raise AssertionError("event stream ended")

        notice = await asyncio.wait_for(until_failed(), 30)
    return Failure(thread_id, waits, notice)
