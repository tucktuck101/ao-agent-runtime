"""The `git` a bash command finds first on its PATH (ADR 0009).

A repository's config can name content filters (`filter.<name>.clean`, `.smudge`, `.process`)
that `git status`, `git diff`, `git add` and `git checkout` run on its files, and the repository
may be a clone nobody has looked at. Settings given in the environment outrank every config file,
so this program, run in place of `git`, asks git which filters the repositories the call will
read name, blanks them in the environment (`with_git_settings`), and then runs the real git. It
does that for the repository git finds from where it was started, following `-C`, `--git-dir`,
`--work-tree` and the environment as git would (git itself answers the queries, with the same
options), and for every submodule, nested one and embedded repository of it, whose `git status`
git runs in a child process that reads that repository's own config.

A call that has no repository, or none git can read, is not asked about anything and runs as it
is. A call that cannot be asked (git does not answer, a config git cannot read, too many
repositories) does not run, and no other call is affected.

`main` is called as `main([SECONDS, MAX_REPOSITORIES, REAL_GIT, N, *N key/value pairs, *git
arguments])` by `python -I
-S` (see `tools._git_shim_folder`). It runs as the Tool user, with whatever is in the workspace as
its working directory (`-I` keeps that off `sys.path`), in front of every git call, so it uses the
standard library only and imports as little of it as it can: `subprocess`, `signal` (through
`enum`) or a `dataclass` cost more than the queries.
"""

from __future__ import annotations

import os
import select
import sys
import time

# `core.worktree` too: where it is set, the repository's work tree, and the gitlinks in it, can be
# any folder.
_QUERIED = r"^(filter\..+\.(clean|smudge|process|required)|core\.worktree)$"
# Variables of the environment that make git read other config than the queries would, or that
# outrank the settings given by `GIT_CONFIG_COUNT`.
_DROPPED = frozenset({"GIT_CONFIG", "GIT_CONFIG_PARAMETERS"})
_NO_REPOSITORY = (
    "not a git repository",
    "invalid gitfile format",
    "no path in gitfile",
    "dubious ownership",  # git reads nothing there either, and runs only where it is not needed
    "cannot change to",
)
_NO_WORK_TREE = "must be run in a work tree"
_GITLINK = b"160000 "
_SIGKILL = 9
_AT_ONCE = 8  # repositories asked about together
# The options before the subcommand that decide which repository git reads (those that take a
# value take it as the next word or after `=`); the others change nothing the queries would see.
_WITH_VALUE = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--config-env"})
_IGNORED_WITH_VALUE = frozenset({"--namespace", "--super-prefix"})
_FLAGS = frozenset({"--bare"})
# Where to read a repository: a folder (None: the working directory), the `GIT_DIR` to give git
# there, and the options of the call.
_Target = tuple[str | None, str | None, list[str]]


def with_git_settings(env: dict[str, str], settings: dict[str, str]) -> dict[str, str]:
    """`env` with `settings` added after any `GIT_CONFIG_COUNT` settings it has. Keys and values
    are the strings of the environment: a name that is not UTF-8 keeps its bytes."""
    try:
        first = max(int(env.get("GIT_CONFIG_COUNT", "0")), 0)
    except ValueError:
        first = 0
    added = {"GIT_CONFIG_COUNT": str(first + len(settings))}
    for offset, (key, value) in enumerate(settings.items()):
        added[f"GIT_CONFIG_KEY_{first + offset}"] = key
        added[f"GIT_CONFIG_VALUE_{first + offset}"] = value
    return {**env, **added}


def discovery_options(args: list[str]) -> list[str]:
    """The options of `git args` before its subcommand that decide which repository git reads."""
    kept: list[str] = []
    i = 0
    while i < len(args) and args[i].startswith("-"):
        option = args[i]
        i += 1
        if option in _WITH_VALUE:
            kept.extend(args[i - 1 : i + 1])
            i += 1
        elif option in _IGNORED_WITH_VALUE:
            i += 1
        elif option in _FLAGS or (
            option.startswith("--") and option.partition("=")[0] in _WITH_VALUE
        ):
            kept.append(option)
    return kept


class Refusal(Exception):
    """Git cannot be asked what a call's git would run."""


class _Probe:
    """One git process asked a question: where, and what it wrote."""

    def __init__(self, where: str, pid: int, out: int, err: int) -> None:
        self.where, self.pid = where, pid
        self.buffers = {out: bytearray(), err: bytearray()}
        self.out_fd, self.err_fd = out, err
        self.code: int | None = None  # None until it has been waited for

    @property
    def out(self) -> bytes:
        return bytes(self.buffers[self.out_fd])

    @property
    def error(self) -> str:
        """The first line git wrote to stderr."""
        text = bytes(self.buffers[self.err_fd]).decode(errors="replace")
        return (text.splitlines() or [""])[0]


class _Walk:
    """The names of the content filters in every repository one call of git could read."""

    def __init__(
        self, git: str, seconds: float, max_repositories: int, env: dict[str, str]
    ) -> None:
        # In a UTF-8 locale git's `.` skips a byte that is not valid UTF-8, and with it a name.
        self._env = {**env, "LC_ALL": "C"}
        self._git = git
        self._seconds = seconds
        self._deadline = time.monotonic() + seconds
        self._max = max_repositories
        self._seen: set[str] = set()  # real paths: a link back to a repository is read once
        self.names: list[str] = []

    def run(self, options: list[str]) -> list[str]:
        """The names, or `Refusal`. `options` are the call's `discovery_options`."""
        gitlinks = self._read([(None, None, options)])
        while gitlinks:
            folders = [folder for folder in gitlinks if self._first_visit(folder)]
            gitlinks = []
            for first in range(0, len(folders), _AT_ONCE):
                batch = folders[first : first + _AT_ONCE]
                gitlinks.extend(self._read([(folder, ".git", []) for folder in batch]))
        return self.names

    def _first_visit(self, folder: str) -> bool:
        real = os.path.realpath(folder)
        if real in self._seen:
            return False
        if len(self._seen) >= self._max:
            raise Refusal(f"more than {self._max} git repositories are reachable from here")
        self._seen.add(real)
        return True

    def _read(self, targets: list[_Target]) -> list[str]:
        """Collect the names in the repository of each of `targets`, and return the folders of
        their checked-out gitlinks. `GIT_DIR` is `.git` for a gitlink, where git's child is
        started like that: with no discovery, so no ownership check, and through a link that
        replaced the gitlink."""
        asked = []
        for folder, git_dir, options in targets:
            queries = [
                ["config", "--null", "--name-only", "--get-regexp", _QUERIED],
                ["ls-files", "--stage", "-z", "--full-name", "--", ":/"],
            ]
            if git_dir is None:
                queries.append(["rev-parse", "--show-toplevel"])
            asked.append([self._start(folder, git_dir, options, query) for query in queries])
        self._wait([probe for group in asked for probe in group])
        found: list[str] = []
        for (folder, git_dir, options), probes in zip(targets, asked, strict=True):
            found.extend(self._digest(folder, git_dir, options, *probes))
        return found

    def _digest(
        self,
        folder: str | None,
        git_dir: str | None,
        options: list[str],
        config: _Probe,
        index: _Probe,
        toplevel: _Probe | None = None,
    ) -> list[str]:
        gitlink = git_dir is not None
        if config.code not in (0, 1):  # 1: no such key
            return self._unreadable(config, gitlink)
        keys = [key for key in config.out.split(b"\0") if key]
        self.names.extend(os.fsdecode(key) for key in keys if key.startswith(b"filter."))
        if toplevel is None and b"core.worktree" in keys:
            # The index names its files from the work tree, which this setting can put anywhere.
            toplevel = self._start(folder, git_dir, options, ["rev-parse", "--show-toplevel"])
            self._wait([toplevel])
        top = folder
        if toplevel is not None:
            if toplevel.code != 0:
                return self._unreadable(toplevel, gitlink)
            top = os.fsdecode(toplevel.out).removesuffix("\n")
            if not gitlink:
                self._seen.add(os.path.realpath(top))
        if index.code != 0:
            return self._unreadable(index, gitlink)
        assert top is not None
        return _checked_out_gitlinks(top, index.out)

    @staticmethod
    def _unreadable(probe: _Probe, gitlink: bool) -> list[str]:
        """No gitlinks to read where git has no repository, or no work tree: nothing is checked
        out. `Refusal` for any other failure, and for every failure in a gitlink, which git
        looks inside whatever it holds."""
        no_repository = any(text in probe.error for text in _NO_REPOSITORY)
        if _NO_WORK_TREE in probe.error or (no_repository and not gitlink):
            return []
        raise Refusal(f"git failed in {probe.where}: {probe.error}")

    def _start(
        self, folder: str | None, git_dir: str | None, options: list[str], query: list[str]
    ) -> _Probe:
        """Start git in `folder` (`-C` is `chdir` before git looks for the repository, which a
        `posix_spawn` has no other way to do) with the options and a query."""
        env = {**self._env, "GIT_DIR": git_dir} if git_dir else self._env
        argv = [self._git, *(["-C", folder] if folder else []), *options, *query]
        where = folder or os.getcwd()
        out_read, out_write = os.pipe()
        err_read, err_write = os.pipe()
        try:
            pid = os.posix_spawn(
                self._git,
                argv,
                env,
                file_actions=[
                    (os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0),
                    (os.POSIX_SPAWN_DUP2, out_write, 1),
                    (os.POSIX_SPAWN_DUP2, err_write, 2),
                ],
            )
        except OSError as exc:
            os.close(out_read)
            os.close(err_read)
            raise Refusal(f"git cannot be started in {where}: {exc.strerror}") from None
        finally:
            os.close(out_write)
            os.close(err_write)
        return _Probe(where, pid, out_read, err_read)

    def _wait(self, probes: list[_Probe]) -> None:
        """Read what the probes write until all have ended; `Refusal` if they take longer than
        the deadline, which no cancellation reaches: a config that includes a named pipe makes
        every git that reads it wait for ever. Every one of them is killed and reaped."""
        poller = select.poll()
        owner = {}
        for probe in probes:
            for fd in probe.buffers:
                poller.register(fd, select.POLLIN)
                owner[fd] = probe
        try:
            while owner:
                remaining = self._deadline - time.monotonic()
                events = poller.poll(remaining * 1000) if remaining > 0 else []
                if not events:
                    where = ", ".join(sorted({probe.where for probe in owner.values()}))
                    raise Refusal(f"git did not answer within {self._seconds:g}s in {where}")
                for fd, _ in events:
                    data = os.read(fd, 65536)
                    if data:
                        owner[fd].buffers[fd] += data
                    else:
                        poller.unregister(fd)
                        os.close(fd)
                        del owner[fd]
            for probe in probes:
                probe.code = os.waitstatus_to_exitcode(os.waitpid(probe.pid, 0)[1])
        finally:
            for fd in owner:
                os.close(fd)
            for probe in probes:
                if probe.code is None:
                    os.kill(probe.pid, _SIGKILL)
                    os.waitpid(probe.pid, 0)


def _checked_out_gitlinks(folder: str, index: bytes) -> list[str]:
    """The folders of the gitlinks in `index` (`git ls-files --stage -z --full-name`: names are
    relative to the work tree `folder`) that hold a checked-out repository, named as git would
    reach them."""
    found = []
    for entry in index.split(b"\0"):
        if entry.startswith(_GITLINK):
            gitlink = os.path.join(folder, os.fsdecode(entry.partition(b"\t")[2]))
            if os.path.lexists(os.path.join(gitlink, ".git")):
                found.append(gitlink)
    return found


def call_environment(env: dict[str, str], enforced: dict[str, str]) -> dict[str, str]:
    """The environment the queries and the real git both get: `env` without the variables that
    change what one git command reads (`GIT_CONFIG` is read by `git config` alone, so the query
    would see a file `git status` does not) or that outrank `GIT_CONFIG_COUNT` settings
    (`GIT_CONFIG_PARAMETERS`), and with the `enforced` settings last, so that no setting of the
    environment replaces them."""
    kept = {k: v for k, v in env.items() if k not in _DROPPED}
    return with_git_settings(kept, enforced)


def main(argv: list[str]) -> int:
    seconds, max_repositories, git, count, *rest = argv
    pairs, args = rest[: 2 * int(count)], rest[2 * int(count) :]
    env = call_environment(dict(os.environ), dict(zip(pairs[::2], pairs[1::2], strict=True)))
    try:
        names = _Walk(git, float(seconds), int(max_repositories), env).run(discovery_options(args))
    except Refusal as refusal:
        print(
            f"git: not run: {refusal}. Before git reads a repository the Tool asks which content "
            "filters it and its submodules name, so that none runs a program (ADR 0009), and git "
            "does not run without the answer.",
            file=sys.stderr,
        )
        return 128
    if names:
        env = with_git_settings(env, dict.fromkeys(names, ""))
    try:
        os.execve(git, [git, *args], env)
    except OSError as exc:
        print(f"git: cannot run {git}: {exc.strerror}", file=sys.stderr)
        return 126
