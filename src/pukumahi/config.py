"""`Settings`: process wiring read once from the environment at startup (credentials included).
What may change while the Agent runs is `agent.yaml` (`harness.agent_config`)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pukumahi.harness.agent_config import ConfigError
from pukumahi.harness.tool_user import ToolUser


def local_timezone(env: Mapping[str, str], localtime: Path = Path("/etc/localtime")) -> ZoneInfo:
    """The zone Schedules are read in: `TZ` (an IANA name such as Pacific/Auckland; the
    container is given it because it cannot see the Mac's /etc/localtime), else the zone
    /etc/localtime points at, else UTC. An unknown `TZ` is an error, not a silent UTC."""
    name = env.get("TZ")
    if not name:
        try:
            _, _, name = str(localtime.resolve()).partition("zoneinfo/")
        except OSError:
            name = ""
    if not name:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ConfigError(f"TZ={name!r} is not a time zone name (e.g. Pacific/Auckland)") from e


@dataclass(frozen=True)
class Settings:
    db_path: Path
    workspace: Path
    memory_dir: Path  # Memory: Markdown files, outside the workspace
    host: str
    port: int
    provider: str  # "openrouter" or "fake"
    fake_script: Path | None  # fake provider only: a rule script (RuleProvider), else it echoes
    openrouter_api_key: str | None
    agent_config_path: Path  # agent.yaml: name, system prompt, model (live-reloaded)
    timezone: ZoneInfo  # the local time zone Schedules are read in
    permissions_path: Path  # permissions.yaml: what Tools may do without an Approval
    tool_user: ToolUser  # the account bash commands run as, when the Agent is root
    fast_forward: bool = False  # tests only: the clock can be moved ahead over the API

    def __post_init__(self) -> None:
        if self.fast_forward and self.provider != "fake":
            raise ConfigError(
                "PUKUMAHI_FAST_FORWARD moves the Agent's clock and is only for tests: it needs "
                "PUKUMAHI_PROVIDER=fake, and this Agent uses the "
                f"{self.provider!r} provider, not the fake provider"
            )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        e = os.environ if env is None else env
        return cls(
            db_path=Path(e.get("PUKUMAHI_DB", "data/pukumahi.db")),
            workspace=Path(e.get("PUKUMAHI_WORKSPACE", "~/pukumahi/workspace")).expanduser(),
            memory_dir=Path(e.get("PUKUMAHI_MEMORY", "~/pukumahi/memory")).expanduser(),
            host=e.get("PUKUMAHI_HOST", "127.0.0.1"),
            port=int(e.get("PUKUMAHI_PORT", "8765")),
            provider=e.get("PUKUMAHI_PROVIDER", "openrouter"),
            fake_script=Path(e["PUKUMAHI_FAKE_SCRIPT"]) if e.get("PUKUMAHI_FAKE_SCRIPT") else None,
            openrouter_api_key=e.get("OPENROUTER_API_KEY"),
            agent_config_path=Path(e.get("PUKUMAHI_AGENT_CONFIG", "agent.yaml")).expanduser(),
            timezone=local_timezone(e),
            permissions_path=Path(e.get("PUKUMAHI_PERMISSIONS", "permissions.yaml")).expanduser(),
            tool_user=ToolUser.from_env(e),
            fast_forward=_switch(e, "PUKUMAHI_FAST_FORWARD"),
        )


def _switch(env: Mapping[str, str], name: str) -> bool:
    value = env.get(name, "")
    if value not in ("", "0", "1"):
        raise ConfigError(f"{name}={value!r} must be 1 (on) or 0 (off)")
    return value == "1"
