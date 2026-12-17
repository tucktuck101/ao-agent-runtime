"""Configuration.

`AgentConfig` is what shapes the Agent's behaviour and may change while it runs (name, system
prompt, model). It lives in `agent.yaml`; `AgentConfigFile` is the callable the Agent invokes
before every model call, and it rereads the file each time, so edits apply to the next call.
`Settings` is process wiring read once from the environment at startup (credentials included).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentConfig:
    name: str = "Pukumahi"
    system_prompt: str = "You are Pukumahi, a helpful always-on assistant."
    model: str = "openai/gpt-4o-mini"


class ConfigError(Exception):
    """`agent.yaml` is missing or invalid; the message names the file and the problem."""


def parse_agent_config(text: str, path: Path) -> AgentConfig:
    """Parse and validate the contents of an `agent.yaml`. Missing keys take their defaults."""
    try:
        data: Any = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ConfigError(f"{path}: not valid YAML: {e}") from e
    if data is None:  # empty or comments only; also what a read caught mid-write looks like
        raise ConfigError(f"{path}: file is empty")
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a mapping of settings, got {type(data).__name__}")
    known = [f.name for f in fields(AgentConfig)]
    for key in data:
        if key not in known:
            raise ConfigError(f"{path}: unknown key {key!r} (expected: {', '.join(known)})")
    for key, value in data.items():
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"{path}: {key!r} must be a non-empty string")
    return AgentConfig(**data)


class AgentConfigFile:
    """The live `agent.yaml`: call it to get the config to use for the next model call.

    The file is reread on every call and parsed only when its contents changed. Comparing contents
    rather than mtime/inode means editors that replace the file, and edits within one timestamp
    tick, are all picked up. If the file becomes invalid or disappears, the last good config stays
    in use and the problem is logged once per distinct problem. Polling like this (no inotify) is
    what works on a bind-mounted config directory, where a read just after a host-side edit may
    briefly see truncated content; the next call after it settles picks up the real file.
    """

    def __init__(self, path: Path, config: AgentConfig, text: str) -> None:
        self.path = path
        self._config = config
        self._text = text
        self._reported: str | None = None

    @classmethod
    def load(cls, path: Path) -> AgentConfigFile:
        """Read the initial config; unlike later reloads, an invalid file here is fatal."""
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            raise ConfigError(f"{path}: cannot read: {e.strerror or e}") from e
        return cls(path, parse_agent_config(text, path), text)

    def __call__(self) -> AgentConfig:
        try:
            text = self.path.read_text(encoding="utf-8")
            if text != self._text:
                self._config = parse_agent_config(text, self.path)
                self._text = text
                log.info("%s reloaded", self.path)
            self._reported = None
        except (OSError, UnicodeDecodeError, ConfigError) as e:
            problem = str(e) if isinstance(e, ConfigError) else f"{self.path}: cannot read: {e}"
            if problem != self._reported:
                self._reported = problem
                log.warning("%s; rejected, keeping the last good config", problem)
        return self._config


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
        )
