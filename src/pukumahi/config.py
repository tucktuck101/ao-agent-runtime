"""Configuration.

`AgentConfig` is what shapes the Agent's behaviour and may change while it runs (name, system
prompt, model); the Agent reads it through a callable before every model call, so live reload
(`agent.yaml`) only has to swap that callable. `Settings` is process wiring read once from the
environment at startup.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AgentConfig:
    name: str = "Pukumahi"
    system_prompt: str = "You are Pukumahi, a helpful always-on assistant."
    model: str = "openai/gpt-4o-mini"


@dataclass(frozen=True)
class Settings:
    db_path: Path
    workspace: Path
    config_dir: Path  # holds agent.yaml and permissions.yaml
    host: str
    port: int
    provider: str  # "openrouter" or "fake"
    openrouter_api_key: str | None
    agent: AgentConfig

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        e = os.environ if env is None else env
        defaults = AgentConfig()
        return cls(
            db_path=Path(e.get("PUKUMAHI_DB", "data/pukumahi.db")),
            workspace=Path(e.get("PUKUMAHI_WORKSPACE", "~/pukumahi/workspace")).expanduser(),
            config_dir=Path(e.get("PUKUMAHI_CONFIG_DIR", "~/pukumahi/config")).expanduser(),
            host=e.get("PUKUMAHI_HOST", "127.0.0.1"),
            port=int(e.get("PUKUMAHI_PORT", "8765")),
            provider=e.get("PUKUMAHI_PROVIDER", "openrouter"),
            openrouter_api_key=e.get("OPENROUTER_API_KEY"),
            agent=AgentConfig(
                name=e.get("PUKUMAHI_NAME", defaults.name),
                system_prompt=e.get("PUKUMAHI_SYSTEM_PROMPT", defaults.system_prompt),
                model=e.get("PUKUMAHI_MODEL", defaults.model),
            ),
        )
