"""Permissions: what the person has allowed the Agent to do without asking.

`permissions.yaml` is a top-level YAML list of rules, one **Tool** plus a pattern each:

    - tool: bash
      pattern: "git status"
    - tool: read
      pattern: "docs/**"

The file is reread on every check, so an edit applies to the next action. It is the person's:
the Agent process appends a rule when the person answers an Approval with "always allow"
(`Permissions.append`), and nothing a Tool or the model does can reach it: `read` and `write`
are confined to the workspace and refuse this file even if it sits inside it, and a `bash`
command that mentions it is never auto-allowed. In the container `bash` also runs as an
unprivileged user that cannot enter the folder. Run directly on a machine, `bash` runs as the
person, so an *approved* command can still change the file; the person sees it before approving.

Patterns (a missing or unreadable file, bad YAML, or a bad entry means "no rule": ask):

- `bash`: a glob over the whole command. `*` matches any text, `?` one character, `\\` makes
  the next character literal. A pattern with no wildcard matches only that exact command. A
  command with shell control syntax (`;`, `&`, `|`, redirects, `$(...)`, backticks, newlines)
  is never matched by a pattern with a wildcard, so `git log *` does not allow `git log; rm x`.
  Nor is a command whose arguments can run, write or reach another host: which programs, and
  which options of theirs, is `safe_commands`' business.
- `read`, `write`: a glob over the path relative to the workspace, in `/` form. `*` and `?`
  stay within one folder, `**` crosses folders, `\\` makes the next character literal. None of
  them matches a name that starts with `.` (`.env`, `.git/`, `src/.cache/`): the pattern has
  to write the dot itself (`.github/**`, `.*`), as in shell globbing and gitignore.

A `write` to a protected path (`protected_paths.py`) is never covered by a rule: it always
asks, and "always allow" is not offered. Reads follow the rules like any other path.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from pukumahi.harness.messages import ToolCall
from pukumahi.harness.protected_paths import is_protected
from pukumahi.harness.reloading import FileProblem, ReloadingFile
from pukumahi.harness.safe_commands import arguments_are_safe, subcommand_words
from pukumahi.harness.tools import ToolError
from pukumahi.runner.tools import confine

PERMITTED_TOOLS = ("bash", "read", "write")


class PermissionsError(Exception):
    """A rule cannot be added to the file without breaking it."""


@dataclass(frozen=True)
class Rule:
    tool: str
    pattern: str

    def to_dict(self) -> dict[str, str]:
        return {"tool": self.tool, "pattern": self.pattern}


@dataclass(frozen=True)
class Allowed:
    """A Permission covers the call."""


@dataclass(frozen=True)
class Ask:
    """No Permission covers the call: the person must approve it. `summary` is one line for
    the person; `always` is the rule "always allow" would add (None: it cannot be allowed
    for good); `generalised` is the wildcard rule "always allow the pattern" would add, set only
    for a `bash` command that rule would match and the argument check accepts (None: not
    offered)."""

    summary: str
    always: Rule | None
    generalised: Rule | None = None


@dataclass(frozen=True)
class Refused:
    """The call must not run, with or without an Approval; `reason` goes to the model."""

    reason: str


Verdict = Allowed | Ask | Refused


class Permissions:
    def __init__(self, path: Path, workspace: Path) -> None:
        self.path = path
        self._workspace = workspace
        # A missing file means no rules; one that cannot be used means none either (ask).
        self._file = ReloadingFile[list[_Compiled]](
            path, self._parse, "those rules are not applied", value=[], fallback=[], missing=""
        )

    # Checking

    def check(self, call: ToolCall) -> Verdict:
        """Is the Tool call allowed by a Permission, to be asked about, or refused?"""
        arguments = call.arguments
        match call.name:
            case "read" | "write" if isinstance(arguments.get("path"), str):
                return self._check_path(call.name, arguments["path"])
            case "bash" if isinstance(arguments.get("command"), str):
                return self._check_command(arguments["command"])
            case "read" | "write" | "bash":
                return Allowed()  # bad arguments: the Tool reports it, nothing to approve
            case _:
                return Ask(f"{call.name} {arguments}", None)

    def _check_path(self, tool: str, raw: str) -> Verdict:
        try:
            path = confine(self._workspace, raw)
        except ToolError as exc:
            return Refused(str(exc))
        except ValueError:
            return Refused(f"invalid path: {raw!r}")
        except RuntimeError:
            return Refused(f"path has a symbolic link loop: {raw!r}")
        if path == self.path.resolve():
            return Refused("permissions.yaml is the operator's: Tools cannot read or change it")
        relative = path.relative_to(self._workspace.resolve()).as_posix()
        if tool == "write" and is_protected(self._workspace, raw):
            # Before any rule: a protected path is never allowed ahead of time or for good.
            return Ask(f"write {relative} (protected path)", None)
        if any(r.rule.tool == tool and r.matches_path(relative) for r in self._load()):
            return Allowed()
        return Ask(f"{tool} {relative}", Rule(tool, _escape(relative)))

    def _check_command(self, command: str) -> Verdict:
        summary = _first_line(f"bash: {command}")
        if self._mentions_the_file(command):
            return Ask(summary, None)
        if any(r.rule.tool == "bash" and r.matches_command(command) for r in self._load()):
            return Allowed()
        return Ask(summary, Rule("bash", _escape(command)), _generalised(command))

    def _mentions_the_file(self, command: str) -> bool:
        resolved = self.path.resolve()
        markers = {self.path.name, str(self.path), str(resolved), str(resolved.parent)}
        return any(marker in command for marker in markers)

    # The file

    def rules(self) -> list[Rule]:
        """The valid rules in the file right now."""
        return [c.rule for c in self._load()]

    def _load(self) -> list[_Compiled]:
        return self._file.get()

    def _parse(self, text: str) -> list[_Compiled]:
        try:
            data: Any = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise FileProblem(f"{self.path}: not valid YAML: {exc}") from exc
        if data is None:
            return []
        if not isinstance(data, list):
            raise FileProblem(f"{self.path}: expected a list of rules, got {type(data).__name__}")
        compiled: list[_Compiled] = []
        for index, entry in enumerate(data, start=1):
            try:
                compiled.append(_compile(entry))
            except ValueError as exc:
                self._file.report(f"{self.path}: rule {index} ignored: {exc}")
        return compiled

    def append(self, rule: Rule) -> bool:
        """Add the rule to the end of the file, keeping everything already in it. Returns
        False if the file already has this rule. Raises `PermissionsError` rather than
        leaving the file invalid. Only the Agent process calls this, on the person's answer."""
        if rule in self.rules():
            return False
        try:
            _compile(rule.to_dict())
        except ValueError as exc:
            raise PermissionsError(str(exc)) from exc
        block = f"- tool: {rule.tool}\n  pattern: {_yaml_string(rule.pattern)}\n"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
        except OSError as exc:
            raise PermissionsError(f"cannot write {self.path}: {exc.strerror}") from exc
        try:
            size = os.fstat(fd).st_size
            existing = os.pread(fd, size, 0).decode("utf-8")
            lead = "\n" if existing and not existing.endswith("\n") else ""
            try:
                written: Any = yaml.safe_load(existing + lead + block)
            except yaml.YAMLError as exc:
                raise PermissionsError(f"{self.path} is not valid YAML; fix it first") from exc
            if not isinstance(written, list) or written[-1] != rule.to_dict():
                raise PermissionsError(f"{self.path} is not a list of rules; fix it first")
            os.write(fd, (lead + block).encode())  # one write: appends never interleave
            os.fsync(fd)
        finally:
            os.close(fd)
        return True


# Patterns


@dataclass(frozen=True)
class _Compiled:
    rule: Rule
    regex: re.Pattern[str]
    wildcard: bool  # the pattern has an unescaped `*` or `?`

    def matches_path(self, relative: str) -> bool:
        return self.regex.fullmatch(relative) is not None

    def matches_command(self, command: str) -> bool:
        if self.regex.fullmatch(command) is None:
            return False
        return not self.wildcard or (not has_shell_control(command) and arguments_are_safe(command))


def _generalised(command: str) -> Rule | None:
    """The rule `<program> <subcommand> *` for the command, if a rule with that wildcard would
    allow this very command: no shell control, the argument check accepts it, and the glob
    matches it (so `gh  issue list` with two spaces is not offered a pattern that misses it)."""
    if has_shell_control(command):
        return None
    words = subcommand_words(command)
    if words is None:
        return None
    rule = Rule("bash", " ".join(words) + " *")
    # A bare `git status` has no argument for the `*` to match: try it with one space after.
    if not _compile(rule.to_dict()).matches_command(command.rstrip() + " "):
        return None
    return rule


def _compile(entry: Any) -> _Compiled:
    if not isinstance(entry, dict) or set(entry) != {"tool", "pattern"}:
        raise ValueError("each rule needs exactly `tool` and `pattern`")
    tool, pattern = entry["tool"], entry["pattern"]
    if tool not in PERMITTED_TOOLS:
        raise ValueError(f"tool must be one of {', '.join(PERMITTED_TOOLS)}, got {tool!r}")
    if not isinstance(pattern, str) or not pattern.strip():
        raise ValueError("pattern must be a non-empty string")
    is_path = tool != "bash"
    if is_path and (pattern.startswith("/") or ".." in pattern.split("/")):
        raise ValueError(f"path pattern must stay inside the workspace: {pattern!r}")
    regex, wildcard = _path_glob(pattern) if is_path else _command_glob(pattern)
    return _Compiled(Rule(tool, pattern), regex, wildcard)


def _command_glob(pattern: str) -> tuple[re.Pattern[str], bool]:
    """`*` matches any text, `?` one character."""
    out: list[str] = []
    wildcard = False
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == "\\" and i + 1 < len(pattern):
            out.append(re.escape(pattern[i + 1]))
            i += 2
        elif c in "*?":
            out.append(".*" if c == "*" else ".")
            wildcard = True
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    return re.compile("".join(out), re.DOTALL), wildcard


_NOT_DOT = r"(?!\.)"  # the next character does not begin a dot-name
# Longest first. `**` also stops at a `/` that is followed by a dot-name.
_PATH_WILDCARDS = (("**", r"(?:[^/]|/(?!\.))*"), ("*", "[^/]*"), ("?", "[^/]"))


def _path_glob(pattern: str) -> tuple[re.Pattern[str], bool]:
    """In a path, `*`, `?` and `**` never match a name that starts with `.`: not at the start of
    a name, and `**` does not cross into one either. Only a `.` the pattern writes matches one."""
    out: list[str] = []
    wildcard = False
    at_start = True  # the next character begins a name of the path
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == "\\" and i + 1 < len(pattern):
            out.append(re.escape(pattern[i + 1]))
            at_start = pattern[i + 1] == "/"
            i += 2
        elif at_start and pattern.startswith("**/", i):
            out.append(rf"(?:{_NOT_DOT}[^/]*/)*")
            wildcard = True
            i += 3
        elif wild := next((w for w in _PATH_WILDCARDS if pattern.startswith(w[0], i)), None):
            token, regex = wild
            out.append((_NOT_DOT if at_start else "") + regex)
            wildcard, at_start = True, False
            i += len(token)
        else:
            out.append(re.escape(c))
            at_start = c == "/"
            i += 1
    return re.compile("".join(out), re.DOTALL), wildcard


def _escape(text: str) -> str:
    """A pattern that matches exactly `text`."""
    return re.sub(r"([*?\\])", r"\\\1", text)


def _yaml_string(text: str) -> str:
    """A YAML double-quoted scalar (JSON strings are valid YAML)."""
    return json.dumps(text, ensure_ascii=False)


def _first_line(text: str) -> str:
    first, *more = text.splitlines() or [""]
    return first + (" ..." if more else "")


def has_shell_control(command: str) -> bool:
    """Does the command use shell syntax that chains, redirects or substitutes (outside quotes
    where quoting makes it literal), or have an unterminated quote?"""
    quote = ""
    i = 0
    while i < len(command):
        c = command[i]
        if quote == "'":
            if c == "'":
                quote = ""
        elif quote == '"':
            if c == "\\":
                i += 1
            elif c == '"':
                quote = ""
            elif c == "`" or command.startswith(("$(", "${"), i):
                return True
        elif c == "\\":
            i += 1
        elif c in "'\"":
            quote = c
        elif c in ";&|<>()`\n\r" or command.startswith(("$(", "${"), i):
            return True
        i += 1
    return bool(quote)
