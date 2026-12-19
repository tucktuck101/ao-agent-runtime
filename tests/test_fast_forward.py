"""Ticket #16: the Agent's clock can be fast-forwarded over the client API, but only when it was
started with `PUKUMAHI_FAST_FORWARD=1` together with the fake provider (so e2e scenarios need
not wait for cron firings or retry backoff). A production Agent has no way to enable it."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import aiohttp
import pytest

from pukumahi.api import ApiServer
from pukumahi.client import AgentClient, NotFound
from pukumahi.config import Settings
from pukumahi.data.sqlite import SqliteStorage
from pukumahi.harness.agent import Agent
from pukumahi.harness.agent_config import AgentConfigFile, ConfigError
from pukumahi.harness.clock import FastForwardClock, SystemClock
from pukumahi.harness.providers.fake import ScriptedProvider
from pukumahi.serve import make_clock
from tests.support import TOOL_USER, AgentHarness, eventually

# -- the clock ---------------------------------------------------------------------------------


async def test_a_fast_forward_clock_runs_in_real_time_until_it_is_moved() -> None:
    clock = FastForwardClock()
    before = datetime.now(UTC)

    assert before <= clock.now() <= datetime.now(UTC)

    await clock.advance(3600)

    assert before + timedelta(hours=1) <= clock.now() <= datetime.now(UTC) + timedelta(hours=1)


async def test_advancing_wakes_exactly_the_sleepers_that_are_due() -> None:
    clock = FastForwardClock()
    woke: list[int] = []

    async def sleeper(seconds: int) -> None:
        await clock.sleep(seconds)
        woke.append(seconds)

    tasks = [asyncio.create_task(sleeper(s)) for s in (60, 3600)]
    await asyncio.sleep(0.01)

    await clock.advance(61)
    await asyncio.sleep(0.01)
    assert woke == [60]

    await clock.advance(3600)
    await asyncio.wait_for(asyncio.gather(*tasks), 5)
    assert woke == [60, 3600]


async def test_a_sleep_measured_before_the_move_still_ends_on_its_real_time() -> None:
    clock = FastForwardClock()

    await asyncio.wait_for(clock.sleep(0.05), 5)  # an ordinary sleep, never advanced


# -- the switch ----------------------------------------------------------------------------------


def test_fast_forward_is_off_unless_asked_for() -> None:
    assert not Settings.from_env({}).fast_forward
    assert not Settings.from_env({"PUKUMAHI_FAST_FORWARD": "0"}).fast_forward
    assert not Settings.from_env(
        {"PUKUMAHI_PROVIDER": "fake", "PUKUMAHI_FAST_FORWARD": ""}
    ).fast_forward
    assert isinstance(make_clock(Settings.from_env({})), SystemClock)


def test_fast_forward_needs_the_fake_provider() -> None:
    env = {"PUKUMAHI_FAST_FORWARD": "1"}

    for provider in (None, "openrouter", "unknown"):
        with pytest.raises(ConfigError, match="fake provider"):
            Settings.from_env(env | ({"PUKUMAHI_PROVIDER": provider} if provider else {}))

    settings = Settings.from_env(env | {"PUKUMAHI_PROVIDER": "fake"})
    assert settings.fast_forward
    assert isinstance(make_clock(settings), FastForwardClock)


def test_a_fast_forward_value_that_is_not_a_switch_is_an_error() -> None:
    with pytest.raises(ConfigError, match="PUKUMAHI_FAST_FORWARD"):
        Settings.from_env({"PUKUMAHI_PROVIDER": "fake", "PUKUMAHI_FAST_FORWARD": "yes"})


# -- over the client API ------------------------------------------------------------------------


async def test_advancing_the_clock_over_the_api_fires_what_is_due(harness: AgentHarness) -> None:
    harness.provider.add("done waiting")
    await harness.client.create_timer("wait for it", in_seconds=3600)

    moved = await harness.client.advance_clock(3600)

    assert moved == harness.clock.now()
    await eventually(lambda: _inbox_has(harness, "done waiting"))


async def _inbox_has(harness: AgentHarness, text: str) -> bool:
    for summary in await harness.client.list_threads():
        view = await harness.client.get_thread(summary.thread.id)
        if text in repr(view.messages):
            return True
    return False


@pytest.mark.parametrize("seconds", [0, -5, "60", True, float("inf")])
async def test_the_clock_only_moves_forward_by_a_number(
    harness: AgentHarness, seconds: object
) -> None:
    before = harness.clock.now()

    async with (
        aiohttp.ClientSession() as session,  # a body the client itself would not send
        session.post(f"{harness.url}/clock/advance", json={"seconds": seconds}) as response,
    ):
        assert response.status == 400

    assert harness.clock.now() == before


async def test_a_real_clock_has_no_way_to_be_advanced(tmp_path: Path) -> None:
    harness = AgentHarness(tmp_path)  # only to borrow its files
    agent = Agent(
        storage=await SqliteStorage.open(harness.db_path),
        provider=ScriptedProvider(),
        clock=SystemClock(),
        workspace=harness.workspace,
        memory_dir=harness.memory_dir,
        config=AgentConfigFile.load(harness.agent_yaml),
        permissions_path=harness.permissions_path,
        timezone=harness.timezone,
        tool_user=TOOL_USER,
    )
    server = ApiServer(agent, port=0)
    await server.start()
    await agent.start()
    try:
        async with AgentClient(server.url) as client:
            with pytest.raises(NotFound):
                await client.advance_clock(3600)
    finally:
        await server.stop()
        await agent.stop()
