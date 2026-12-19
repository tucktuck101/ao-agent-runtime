"""`pukumahi-agent`: run the Agent process until interrupted."""

from __future__ import annotations

import asyncio
import logging
import os
import signal

from pukumahi.api import ApiServer
from pukumahi.config import Settings
from pukumahi.data.sqlite import SqliteStorage
from pukumahi.harness.agent import Agent
from pukumahi.harness.agent_config import AgentConfigFile, ConfigError
from pukumahi.harness.clock import Clock, FastForwardClock, SystemClock
from pukumahi.harness.provider import Provider
from pukumahi.harness.providers.fake import RuleProvider, ScriptedProvider, echo
from pukumahi.harness.providers.openrouter import OpenRouterProvider
from pukumahi.peers import ToolUserGuard


def make_provider(settings: Settings) -> Provider:
    if settings.provider == "fake":
        if settings.fake_script is not None:
            return RuleProvider(settings.fake_script)
        return ScriptedProvider(fallback=echo)
    if settings.provider == "openrouter":
        if not settings.openrouter_api_key:
            raise SystemExit("OPENROUTER_API_KEY is not set")
        return OpenRouterProvider(settings.openrouter_api_key)
    raise SystemExit(f"unknown PUKUMAHI_PROVIDER: {settings.provider!r}")


def make_clock(settings: Settings) -> Clock:
    if settings.fast_forward:
        logging.getLogger(__name__).warning(
            "PUKUMAHI_FAST_FORWARD is on: anyone who can reach the API can move this Agent's "
            "clock ahead. For tests only."
        )
        return FastForwardClock()
    return SystemClock()


async def run(settings: Settings) -> None:
    try:
        config = AgentConfigFile.load(settings.agent_config_path)
    except ConfigError as e:
        raise SystemExit(str(e)) from e
    storage = await SqliteStorage.open(settings.db_path)
    try:
        agent = Agent(
            storage=storage,
            provider=make_provider(settings),
            clock=make_clock(settings),
            workspace=settings.workspace,
            timezone=settings.timezone,
            memory_dir=settings.memory_dir,
            config=config,
            permissions_path=settings.permissions_path,
            tool_user=settings.tool_user,
        )
    except ValueError as e:
        await storage.close()
        raise SystemExit(str(e)) from e
    tool_user = settings.tool_user
    tool_user.prepare_home(os.geteuid())
    # Commands run as the Tool user share the container's network: keep them off the API.
    guard = ToolUserGuard(tool_user.uid) if tool_user.in_force(os.geteuid()) else None
    server = ApiServer(agent, settings.host, settings.port, guard=guard)
    await server.start()
    await agent.start()
    logging.getLogger(__name__).info("Agent listening on %s", server.url)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        await stop.wait()
    finally:
        await server.stop()
        await agent.stop()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    try:
        settings = Settings.from_env()
    except ConfigError as e:
        raise SystemExit(str(e)) from e
    asyncio.run(run(settings))
