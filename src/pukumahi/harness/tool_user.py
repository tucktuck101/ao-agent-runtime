"""The Tool user: the unprivileged account the bash Tool's commands run as when the Agent is root
(the container), so a command cannot reach what only the Agent may (see ADR-0006)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import NotRequired, TypedDict

# The image creates this account (the Dockerfile reads these from its environment); a local run
# never uses it, because the Agent is not root there.
DEFAULT_UID = 10001
DEFAULT_GID = 10001
DEFAULT_HOME = Path("/home/tool")


class SpawnOptions(TypedDict):
    """What starting a command as the Tool user adds to `create_subprocess_exec`."""

    env: dict[str, str]
    user: NotRequired[int]
    group: NotRequired[int]
    extra_groups: NotRequired[list[int]]


@dataclass(frozen=True)
class ToolUser:
    uid: int = DEFAULT_UID
    gid: int = DEFAULT_GID
    home: Path = DEFAULT_HOME  # HOME for commands: the Agent's own (root's) home is not theirs

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> ToolUser:
        return cls(
            uid=int(env.get("PUKUMAHI_TOOL_UID", DEFAULT_UID)),
            gid=int(env.get("PUKUMAHI_TOOL_GID", DEFAULT_GID)),
            home=Path(env.get("PUKUMAHI_TOOL_HOME", DEFAULT_HOME)),
        )

    def in_force(self, euid: int) -> bool:
        """Commands drop to this account only when the Agent is root; otherwise they keep the
        Agent's identity (local runs and tests)."""
        return euid == 0 and self.uid != 0

    def spawn_options(self, env: dict[str, str], euid: int) -> SpawnOptions:
        """Options for starting a command with the Agent's `env`."""
        if not self.in_force(euid):
            return {"env": env}
        return {
            "env": {**env, "HOME": str(self.home)},
            "user": self.uid,
            "group": self.gid,
            "extra_groups": [],  # not root's supplementary groups either
        }

    def prepare_home(self, euid: int) -> None:
        """Hand the home folder to the account. The image mounts a fresh tmpfs there on every
        start (so nothing a command left in its home outlives a restart), and a new mount is
        owned by root."""
        if self.in_force(euid) and self.home.is_dir():
            os.chown(self.home, self.uid, self.gid, follow_symlinks=False)
            self.home.chmod(0o700)
