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
import atexit
import contextlib
import functools
import os
import shlex
import shutil
import signal
import sys
import tempfile
from pathlib import Path
from typing import IO, Any

from pukumahi.harness.provider import ToolSpec
from pukumahi.harness.tool_user import ToolUser
from pukumahi.harness.tools import Tool, ToolError, ToolOutput
from pukumahi.runner import git_guard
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
# The content filters a repository names have no fixed key: a `git` ahead of the real one on the
# commands' PATH asks git for them at each call and blanks them (`git_guard`, ADR 0009). `git`
# must be the first word of a wildcard rule's command for that to hold (`safe_commands`).
GIT_QUERY_SECONDS = 10.0  # for the queries of one call of git
MAX_REPOSITORIES = 64  # one call of git reads at most this many: each costs git processes


@functools.cache
def _git_shim_folder(
    real_git: str, seconds: float, max_repositories: int, enforced: tuple[tuple[str, str], ...]
) -> str:
    """A folder, only the Agent may write, with a `git` that runs `git_guard` and then
    `real_git`. Made once per process and removed when it exits."""
    folder = tempfile.mkdtemp(prefix="pukumahi-git-")
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    os.chmod(folder, 0o755)  # the Tool user enters it
    shim = Path(folder, "git")
    # `-I` and `-S`: no environment variable, user site or working directory reaches the guard,
    # and no `site` start-up; it is imported from its own folder (and so from its compiled file).
    load = (
        f"import sys; sys.path.append({str(Path(git_guard.__file__).parent)!r}); import git_guard"
    )
    program = f"{load}; sys.exit(git_guard.main(sys.argv[1:]))"
    command = shlex.join(
        [
            sys.executable,
            "-I",
            "-S",
            "-c",
            program,
            str(seconds),
            str(max_repositories),
            real_git,
            str(len(enforced)),
            *(word for pair in enforced for word in pair),
        ]
    )
    shim.write_text(f'#!/bin/sh\nexec {command} "$@"\n')
    shim.chmod(0o755)
    return folder


def _command_env() -> dict[str, str]:
    """The environment of a bash command: the Agent's, without its secrets, the git settings
    that are off, and `git` found first in the folder of the guard."""
    env = {k: v for k, v in os.environ.items() if k not in _SECRET_ENV}
    env = git_guard.with_git_settings(env, _GIT_SETTINGS_OFF)
    if real_git := shutil.which("git", path=env.get("PATH")):
        shim = _git_shim_folder(
            os.path.abspath(real_git),
            GIT_QUERY_SECONDS,
            MAX_REPOSITORIES,
            tuple(_GIT_SETTINGS_OFF.items()),
        )
        env["PATH"] = shim + os.pathsep + env.get("PATH", os.defpath)
    return env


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
    root = str(await asyncio.to_thread(_root, workspace))
    env = await asyncio.to_thread(_command_env)
    # Output goes to a file, not a pipe: the command is done when the shell exits, even if it
    # left a background process holding the output open.
    with tempfile.TemporaryFile() as out:
        proc = await asyncio.create_subprocess_exec(
            "bash",
            "-c",
            command,
            cwd=root,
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
