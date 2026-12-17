"""`AgentConfig` is what shapes the Agent's behaviour and may change while it runs (name, system
prompt, model). It lives in `agent.yaml`; `AgentConfigFile` is the callable the Agent invokes
before every model call, and it rereads the file each time (see `reloading`), so edits apply to
the next call. If the file becomes invalid or disappears, the last good config stays in use.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

import yaml

from pukumahi.harness.reloading import FileProblem, ReloadingFile


@dataclass(frozen=True)
class AgentConfig:
    name: str = "Pukumahi"
    system_prompt: str = "You are Pukumahi, a helpful always-on assistant."
    model: str = "openai/gpt-4o-mini"


class ConfigError(FileProblem):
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
    """The live `agent.yaml`: call it to get the config to use for the next model call."""

    def __init__(self, path: Path, config: AgentConfig, text: str) -> None:
        self.path = path
        self._file = ReloadingFile(
            path,
            lambda text: parse_agent_config(text, path),
            "rejected, keeping the last good config",
            value=config,
            text=text,
        )

    @classmethod
    def load(cls, path: Path) -> AgentConfigFile:
        """Read the initial config; unlike later reloads, an invalid file here is fatal."""
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            raise ConfigError(f"{path}: cannot read: {e.strerror or e}") from e
        return cls(path, parse_agent_config(text, path), text)

    def __call__(self) -> AgentConfig:
        return self._file.get()
