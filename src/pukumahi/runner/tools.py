"""The workspace Tools: `read`, `write` and `bash`.

`read` and `write` are confined to the workspace folder: symlinks are resolved first, so a link
out of the workspace does not escape it, and the file is then opened without following any link,
so one put in its place afterwards (the Tool user shares the workspace) does not redirect it
either. `bash` runs with the workspace as its working directory; it is not sandboxed (the
container is the boundary, see the spec), but when the Agent runs as root (the container) it
runs as the unprivileged `ToolUser`, so a command cannot read the Agent's `/proc/<pid>/environ`,
nor write what only the Agent may (the config, Memory and data folders the image keeps out of
the Tool user's reach).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import tempfile
from pathlib import Path
from typing import IO, Any

from pukumahi.harness.provider import ToolSpec
from pukumahi.harness.tool_user import ToolUser
from pukumahi.harness.tools import Tool, ToolError, ToolOutput
from pukumahi.runner.beneath import open_beneath

MAX_OUTPUT_CHARS = 50_000
# Never handed to commands the model runs.
_SECRET_ENV = ("OPENROUTER_API_KEY",)
# git reads settings from the repository, and a repository (a clone, or one a command edited) can
# name programs there that run on `git status` (fsmonitor), `git commit` (hooks) or `git log
# --format=%GS` (gpg). Settings given in the environment outrank every config file, so a command
# runs none of them (the fix pattern of GHSA-6hqx-gqrx-c5r2). They also reach the processes git
# starts in submodules, which read the submodule's own config. Not here: `diff.external`, which
# git reads an empty value of as a program to run (every `git diff` fails), and the per-file
# drivers (`diff.<name>.command`, `diff.<name>.textconv`), which have no fixed key. The
# safe-command check keeps what reaches them out of wildcard rules (`safe_commands`), and the
# template's `git diff` rule switches them off with options. `diff.submodule=short` keeps the
# repository's setting `diff` from showing a changed submodule by running `git diff` inside it,
# which does not take `--no-ext-diff` or `--no-textconv` from the command (ADR 0008).
_GIT_SETTINGS_OFF = {
    "core.fsmonitor": "false",
    "core.hooksPath": "/dev/null",
    "core.pager": "cat",
    "diff.submodule": "short",
    "log.showSignature": "false",
    "gpg.program": "/bin/false",
    "gpg.openpgp.program": "/bin/false",
    "gpg.x509.program": "/bin/false",
    "gpg.ssh.program": "/bin/false",
}
# The content filters a repository names (`filter.<name>.clean`, `.smudge`, `.process`) run on
# `git status` and `git diff` for every changed file its attributes give that filter. The names
# are the repository's, so they are asked of git for each command and set to nothing, which git
# reads as "no filter" (`.required` too, or git stops with "filter failed"; ADR 0008). The
# settings are the environment's, so they also reach a submodule's `git status`, which hashes
# its files through the filters of its own config: the names of every repository git can reach
# from here are collected, not only the first one's.
_FILTER_SETTINGS = r"^filter\..+\.(clean|smudge|process|required)$"
_GITLINK = b"160000 "
_QUERIES_AT_ONCE = 16


async def _filters_off(workspace: Path, tool_user: ToolUser, env: dict[str, str]) -> dict[str, str]:
    """`_FILTER_SETTINGS` settings in the config of the repository git finds in the workspace and
    of every repository below it that `git status` there would look inside (a gitlink with a
    checked-out repository: a submodule, a nested one, or an embedded repository with no
    `.gitmodules` entry), each set to nothing. Empty if git is missing or cannot read a config."""
    env = _with_git_settings(env, _GIT_SETTINGS_OFF)
    slots = asyncio.Semaphore(_QUERIES_AT_ONCE)
    names: dict[str, str] = {}
    visited: set[Path] = set()

    async def git(folder: Path, *args: str) -> bytes:
        async with slots:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "git",
                    *args,
                    cwd=folder,
                    **tool_user.spawn_options(env, os.geteuid()),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
            except OSError:  # git is missing, or the folder is gone
                return b""
            out, _ = await proc.communicate()
            return out

    async def visit(folder: Path) -> None:
        if folder in visited:  # a link back to a folder already read
            return
        visited.add(folder)
        config, index, top = await asyncio.gather(
            git(folder, "config", "--null", "--name-only", "--get-regexp", _FILTER_SETTINGS),
            git(folder, "ls-files", "--stage", "-z", "--full-name", "--", ":/"),
            git(folder, "rev-parse", "--show-toplevel"),
        )
        names.update(dict.fromkeys(filter(None, config.decode(errors="replace").split("\0")), ""))
        nested = _checked_out_gitlinks(Path(os.fsdecode(top.rstrip(b"\n")) or folder), index)
        await asyncio.gather(*(visit(sub) for sub in nested))

    await visit(_root(workspace))
    return names


def _checked_out_gitlinks(top: Path, index: bytes) -> list[Path]:
    """The folders of the gitlinks in `index` (`git ls-files --stage -z --full-name` of the
    repository at `top`) that hold a checked-out repository. One reached through a link out of
    the repository is left out: git does not look inside it."""
    top = top.resolve()
    found = []
    for entry in index.split(b"\0"):
        if entry.startswith(_GITLINK):
            folder = (top / os.fsdecode(entry.partition(b"\t")[2])).resolve()
            if folder.is_relative_to(top) and (folder / ".git").exists():
                found.append(folder)
    return found


def _with_git_settings(env: dict[str, str], settings: dict[str, str]) -> dict[str, str]:
    """`env` with `settings` added after any `GIT_CONFIG_COUNT` settings it has."""
    try:
        first = max(int(env.get("GIT_CONFIG_COUNT", "0")), 0)
    except ValueError:
        first = 0
    added = {"GIT_CONFIG_COUNT": str(first + len(settings))}
    for offset, (key, value) in enumerate(settings.items()):
        added[f"GIT_CONFIG_KEY_{first + offset}"] = key
        added[f"GIT_CONFIG_VALUE_{first + offset}"] = value
    return {**env, **added}


def workspace_tools(workspace: Path, tool_user: ToolUser) -> list[Tool]:
    return [
        Tool(
            ToolSpec(
                "read",
                "Read a text file in the workspace. Relative paths start at the workspace root.",
                _schema({"path": "File to read."}),
            ),
            lambda args: _read(workspace, args),
        ),
        Tool(
            ToolSpec(
                "write",
                "Write a text file in the workspace, replacing it if it exists and creating "
                "folders as needed.",
                _schema({"path": "File to write.", "content": "Full new content of the file."}),
            ),
            lambda args: _write(workspace, args),
        ),
        Tool(
            ToolSpec(
                "bash",
                "Run a shell command with bash in the workspace folder. Returns the combined "
                "output (stdout and stderr) and, if it failed, the exit code.",
                _schema({"command": "The command to run."}),
            ),
            lambda args: _bash(workspace, tool_user, args),
        ),
    ]


def _schema(properties: dict[str, str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {k: {"type": "string", "description": d} for k, d in properties.items()},
        "required": list(properties),
    }


def _string(arguments: dict[str, Any], name: str) -> str:
    value = arguments.get(name)
    if not isinstance(value, str):
        raise ToolError(f"missing or invalid argument: {name} must be a string")
    return value


def _root(workspace: Path) -> Path:
    return workspace.resolve()


def confine(workspace: Path, raw: str) -> Path:
    """The real path `raw` names, if it is inside the workspace; else `ToolError`."""
    root = _root(workspace)
    path = (root / raw).resolve()  # an absolute `raw` replaces the root
    if not path.is_relative_to(root):
        raise ToolError(f"path is outside the workspace: {raw}")
    return path


def read_confined(workspace: Path, path: Path, limit: int) -> bytes:
    """Up to `limit` bytes of the file at `path`, which `confine` returned for this workspace."""
    fd = open_beneath(_root(workspace), path, os.O_RDONLY)
    with os.fdopen(fd, "rb") as f:
        return f.read(limit)


def write_confined(workspace: Path, path: Path, data: bytes) -> int:
    """Replace the file at `path`, which `confine` returned for this workspace, with `data`
    (missing folders are created); the number of bytes written. A file with more than one name
    is refused: a command can make `agent/x` another name for `.git/config`, and writing in
    place would change that too."""
    fd = open_beneath(_root(workspace), path, os.O_WRONLY | os.O_CREAT, make_parents=True)
    with os.fdopen(fd, "wb") as f:
        if os.fstat(fd).st_nlink > 1:
            raise ToolError(f"refusing to write a file with more than one hard link: {path.name}")
        f.truncate(0)
        return f.write(data)


async def _read(workspace: Path, arguments: dict[str, Any]) -> ToolOutput:
    raw = _string(arguments, "path")
    path = confine(workspace, raw)

    def read() -> str:
        try:
            data = read_confined(workspace, path, MAX_OUTPUT_CHARS * 4 + 1)
        except FileNotFoundError:
            raise ToolError(f"no such file: {raw}") from None
        except IsADirectoryError:
            raise ToolError(f"is a directory, not a file: {raw}") from None
        text = data.decode(errors="replace")
        if len(data) > MAX_OUTPUT_CHARS * 4 or len(text) > MAX_OUTPUT_CHARS:
            note = f"\n[truncated: showing the first {MAX_OUTPUT_CHARS} characters]"
            return text[:MAX_OUTPUT_CHARS] + note
        return text

    return ToolOutput(await asyncio.to_thread(read))


async def _write(workspace: Path, arguments: dict[str, Any]) -> ToolOutput:
    raw = _string(arguments, "path")
    content = _string(arguments, "content")
    path = confine(workspace, raw)

    def write() -> int:
        try:
            return write_confined(workspace, path, content.encode())
        except (IsADirectoryError, FileExistsError, NotADirectoryError) as exc:
            raise ToolError(f"cannot write {raw}: {exc.strerror}") from None

    size = await asyncio.to_thread(write)
    return ToolOutput(f"Wrote {size} bytes to {raw}")


async def _bash(workspace: Path, tool_user: ToolUser, arguments: dict[str, Any]) -> ToolOutput:
    command = _string(arguments, "command")
    env = {k: v for k, v in os.environ.items() if k not in _SECRET_ENV}
    env = _with_git_settings(env, _GIT_SETTINGS_OFF | await _filters_off(workspace, tool_user, env))
    # Output goes to a file, not a pipe: the command is done when the shell exits, even if it
    # left a background process holding the output open.
    with tempfile.TemporaryFile() as out:
        proc = await asyncio.create_subprocess_exec(
            "bash",
            "-c",
            command,
            cwd=_root(workspace),
            **tool_user.spawn_options(env, os.geteuid()),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=out,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            code = await proc.wait()
        except asyncio.CancelledError:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            await proc.wait()
            raise
        text = await asyncio.to_thread(_tail, out)
    if code != 0:
        return ToolOutput(f"{text.rstrip()}\n[exit code {code}]".lstrip("\n"), is_error=True)
    return ToolOutput(text or "(no output)")


def _tail(f: IO[bytes]) -> str:
    size = f.seek(0, os.SEEK_END)
    f.seek(max(0, size - MAX_OUTPUT_CHARS * 4))
    text = f.read().decode(errors="replace")
    if size > MAX_OUTPUT_CHARS * 4 or len(text) > MAX_OUTPUT_CHARS:
        note = f"[truncated: showing the last {MAX_OUTPUT_CHARS} characters]\n"
        return note + text[-MAX_OUTPUT_CHARS:]
    return text
