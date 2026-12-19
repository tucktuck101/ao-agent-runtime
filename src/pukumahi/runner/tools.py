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
from dataclasses import dataclass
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
# are the repository's, so git is asked for them before each command and they are set to
# nothing, which git reads as "no filter" (`.required` too, or git stops with "filter failed";
# ADR 0008). The settings are the environment's, so they also reach a submodule's `git status`,
# which hashes its files through the filters of its own config: the names of every repository
# git can reach from the workspace are collected, not only the first one's. A command is not
# run when git cannot be asked: it does not answer in `GIT_QUERY_SECONDS`, it fails in a
# repository it would look inside, or the workspace reaches more than `MAX_REPOSITORIES`.
_FILTER_SETTINGS = r"^filter\..+\.(clean|smudge|process|required)$"
GIT_QUERY_SECONDS = 10.0  # for all the queries of one command together
MAX_REPOSITORIES = 64
_GITLINK = b"160000 "
_QUERIES_AT_ONCE = 16


async def _reachable_filters_off(
    root: str, tool_user: ToolUser, env: dict[str, str]
) -> dict[str, str]:
    """The `_FILTER_SETTINGS` settings in the repositories git would read from `root` (the
    workspace; see `_RepositoryWalk`), each set to nothing. `ToolError` if git cannot be asked."""
    walk = _RepositoryWalk(tool_user, env)
    try:
        async with asyncio.timeout(GIT_QUERY_SECONDS):
            reason = await walk.run(root)
    except TimeoutError:
        where = ", ".join(sorted(walk.waiting))
        reason = f"git did not answer within {GIT_QUERY_SECONDS:g}s in {where}"
    if reason:
        raise ToolError(
            f"not run: {reason}. Before each command the Tool asks git which content filters "
            "the repositories of the workspace name, so that none runs a program (ADR 0008), "
            "and it does not run a command without the answer."
        )
    return dict.fromkeys(walk.names, "")


@dataclass(frozen=True)
class _Answer:
    code: int
    out: bytes
    error: str  # the first line git wrote to stderr


class _Refusal(Exception):
    """Git cannot be asked what a command's git would run."""


class _RepositoryWalk:
    """Asks git, in the repository it finds from a folder and in every repository below it that
    `git status` there would look inside, for the names of the content filters. Those are the
    checked-out gitlinks of each index: a submodule, a nested one, or an embedded repository
    with no `.gitmodules` entry. Git starts the check in a gitlink's folder with `GIT_DIR=.git`,
    which skips the ownership check and follows a link out of the repository, so the queries
    for a gitlink do the same, and ask in the folder as it is named, not as it resolves."""

    def __init__(self, tool_user: ToolUser, env: dict[str, str]) -> None:
        self._tool_user = tool_user
        # In a UTF-8 locale git's `.` skips a byte that is not valid UTF-8, and with it a name.
        self._env = {**env, "LC_ALL": "C"}
        self._slots = asyncio.Semaphore(_QUERIES_AT_ONCE)
        self._seen: set[str] = set()  # real paths: a link back to a repository is read once
        self.names: list[str] = []
        self.waiting: set[str] = set()  # folders a git is still running in, after a timeout

    async def run(self, root: str) -> str | None:
        """Collect the names; the reason it had to stop, or None."""
        reason = None
        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(self._visit(group, root, nested=False))
        except* _Refusal as refusals:
            reason = str(refusals.exceptions[0])
        return reason

    async def _visit(self, group: asyncio.TaskGroup, folder: str, *, nested: bool) -> None:
        real = await asyncio.to_thread(os.path.realpath, folder)
        if real in self._seen:
            return
        if len(self._seen) == MAX_REPOSITORIES:
            raise _Refusal(
                f"more than {MAX_REPOSITORIES} git repositories are reachable from the workspace "
                "(submodules, nested and embedded repositories)"
            )
        self._seen.add(real)
        config = group.create_task(
            self._ask(
                folder, nested, "config", "--null", "--name-only", "--get-regexp", _FILTER_SETTINGS
            )
        )
        index = group.create_task(
            self._ask(folder, nested, "ls-files", "--stage", "-z", "--", ":/")
        )
        config_answer, index_answer = await config, await index
        if config_answer is None or index_answer is None:  # git is not installed
            return
        if index_answer.code != 0:
            if not nested and "not a git repository" in index_answer.error:
                return  # nothing for git to read here
            raise _Refusal(f"git failed in {folder}: {index_answer.error}")
        if config_answer.code not in (0, 1):  # 1: no such setting
            raise _Refusal(f"git failed in {folder}: {config_answer.error}")
        self.names.extend(os.fsdecode(name) for name in config_answer.out.split(b"\0") if name)
        for gitlink in await asyncio.to_thread(_checked_out_gitlinks, folder, index_answer.out):
            group.create_task(self._visit(group, gitlink, nested=True))

    async def _ask(self, folder: str, nested: bool, *args: str) -> _Answer | None:
        """Run `git args` in `folder`, killed if this is cancelled; None if git cannot be
        started because it is not installed."""
        env = {**self._env, "GIT_DIR": ".git"} if nested else self._env
        async with self._slots:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "git",
                    *args,
                    cwd=folder,
                    **self._tool_user.spawn_options(env, os.geteuid()),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                )
            except FileNotFoundError:
                return None
            except OSError as exc:
                raise _Refusal(f"git cannot be started in {folder}: {exc.strerror}") from None
            self.waiting.add(folder)
            try:
                out, err = await proc.communicate()
            except BaseException:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                await proc.wait()
                raise
            self.waiting.discard(folder)
            error = (err.decode(errors="replace").splitlines() or [""])[0]
            return _Answer(await proc.wait(), out, error)


def _checked_out_gitlinks(folder: str, index: bytes) -> list[str]:
    """The folders of the gitlinks in `index` (`git ls-files --stage -z` run in `folder`: names
    are relative to it) that hold a checked-out repository, named as git would reach them."""
    found = []
    for entry in index.split(b"\0"):
        if entry.startswith(_GITLINK):
            gitlink = os.path.join(folder, os.fsdecode(entry.partition(b"\t")[2]))
            if os.path.lexists(os.path.join(gitlink, ".git")):
                found.append(gitlink)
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
    root = str(await asyncio.to_thread(_root, workspace))
    env = {k: v for k, v in os.environ.items() if k not in _SECRET_ENV}
    env = _with_git_settings(env, _GIT_SETTINGS_OFF)
    env = _with_git_settings(env, await _reachable_filters_off(root, tool_user, env))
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
