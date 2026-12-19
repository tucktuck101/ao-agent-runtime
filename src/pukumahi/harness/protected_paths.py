"""Protected paths: files whose change makes code run on the person's machine later.

A write to `.git/config` or `.git/hooks/*` (git runs the programs they name), `.vscode/` and
`.idea/` (editor tasks and settings), `.envrc`, shell rc files, `package.json`, `Makefile` and the
configuration folders of other coding agents (CVE-2025-53773, -54135, -59536) is not something a
rule may pre-approve: the person is asked every time and "always allow" is not offered. The list
follows Claude Code's "protected paths" plus the `package.json` and `Makefile` of #20.

The workspace is a macOS bind mount, which is case-insensitive and folds Unicode case and
composition, so names are compared after `normalise`. A link can hide a protected name in either
direction (`agent/x -> ../.git`, or `.vscode -> agent/real`, which the editor on the Mac still
opens as `.vscode/settings.json`), so `is_protected` walks the path one component at a time,
following links, and judges every name it passes through, not only the final real path.

Reads are not protected: reading `.git/config` or `package.json` runs nothing. What a read may
reach is the rule's business (a wildcard does not match a name starting with `.`).
"""

from __future__ import annotations

import os
import unicodedata
from collections import deque
from pathlib import Path

_MAX_LINKS = 40  # as in the Linux kernel; a path with more is a loop or hostile

# A folder, wherever it is in the workspace: everything under it is protected. A name with a
# `/` is a sequence of consecutive folders.
_FOLDERS = (
    ".git",
    ".config/git",
    ".vscode",
    ".idea",
    ".husky",
    ".devcontainer",
    ".github",
    ".cargo",
    ".yarn",
    ".mvn",
    # configuration folders of other coding agents
    ".claude",
    ".cursor",
    ".codex",
    ".gemini",
    ".windsurf",
    ".agents",
    ".continue",
    ".copilot",
    ".zed",
)

# A file, wherever it is in the workspace.
_FILES = (
    ".gitconfig",
    ".gitmodules",
    ".bashrc",
    ".bash_profile",
    ".bash_login",
    ".bash_aliases",
    ".bash_logout",
    ".zshrc",
    ".zprofile",
    ".zshenv",
    ".zlogin",
    ".zlogout",
    ".profile",
    ".envrc",
    ".npmrc",
    ".yarnrc",
    ".yarnrc.yml",
    ".pnp.cjs",
    ".pnp.loader.mjs",
    ".pnpmfile.cjs",
    "bunfig.toml",
    ".bunfig.toml",
    ".bazelrc",
    ".bazelversion",
    ".bazeliskrc",
    ".pre-commit-config.yaml",
    "lefthook.yml",
    "lefthook.yaml",
    ".lefthook.yml",
    ".lefthook.yaml",
    "gradle-wrapper.properties",
    "maven-wrapper.properties",
    ".devcontainer.json",
    ".ripgreprc",
    "pyrightconfig.json",
    ".mcp.json",
    ".claude.json",
    "package.json",
    "Makefile",  # names are compared folded: also `makefile`, `MAKEFILE`
    "GNUmakefile",
)


def normalise(name: str) -> str:
    """How the Mac's file system sees a name: Unicode-composition and case insensitive."""
    folded = unicodedata.normalize("NFD", name).casefold()
    return unicodedata.normalize("NFD", folded)


_FOLDER_SEQUENCES = tuple(tuple(normalise(part) for part in f.split("/")) for f in _FOLDERS)
_FOLDER_NAMES = frozenset(s[0] for s in _FOLDER_SEQUENCES if len(s) == 1)
_FILE_NAMES = frozenset(normalise(f) for f in _FILES)


def is_protected(root: Path, raw: str, resolved: Path) -> bool:
    """Is writing the file `raw` names in the workspace `root` (a resolved path) a write to a
    protected path? `resolved` is what `confine` made of `raw`. A path that cannot be followed
    to its end (a loop) counts as protected."""
    names = _names_on_the_way(root, raw)
    if names is None:
        return True
    names += [normalise(part) for part in resolved.relative_to(root).parts]
    return _protected(names)


def _protected(names: list[str]) -> bool:
    # A file name counts wherever it is in the path: a link named `package.json`, or a folder,
    # is as suspect as the file, and over-asking about a folder so named costs nothing.
    if any(name in _FOLDER_NAMES or name in _FILE_NAMES for name in names):
        return True
    return any(_contains(names, sequence) for sequence in _FOLDER_SEQUENCES if len(sequence) > 1)


def _contains(names: list[str], sequence: tuple[str, ...]) -> bool:
    width = len(sequence)
    return any(tuple(names[i : i + width]) == sequence for i in range(len(names) - width + 1))


def _names_on_the_way(root: Path, raw: str) -> list[str] | None:
    """Every name the path passes through, following each link as the file system would (a
    link's own name, then the names of its target). None if it passes more links than
    `_MAX_LINKS`."""
    start = Path(raw)
    if start.is_absolute():
        try:
            parts = list(start.relative_to(root).parts)
        except ValueError:
            return []  # reaches the workspace by another spelling; the real path still counts
    else:
        parts = list(start.parts)
    pending = deque(parts)
    current = root
    names: list[str] = []
    links = 0
    while pending:
        part = pending.popleft()
        if part in ("", "."):
            continue
        if part == "..":
            if current != root:
                current = current.parent
            continue
        names.append(normalise(part))
        candidate = current / part
        if not candidate.is_symlink():
            current = candidate
            continue
        links += 1
        if links > _MAX_LINKS:
            return None
        target = Path(os.readlink(candidate))
        if target.is_absolute():
            try:
                target_parts = list(target.relative_to(root).parts)
            except ValueError:
                return names  # leaves the workspace: `confine` has already refused that
            current = root
        else:
            target_parts = list(target.parts)
        pending.extendleft(reversed(target_parts))
    return names
