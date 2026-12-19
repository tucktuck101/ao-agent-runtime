"""Argument-aware checks for bash rules with a wildcard (#21).

`has_shell_control` stops a command from chaining, but a single program can still run or write
things through its own arguments: `find . -exec sh -c ... \\;`, `git log --output=f`,
`rg --pre cmd`, `sed ... e`, `xargs`, `gh issue list -R example.com/a/b` (which sends the request
to that host).
So a rule with a `*` or `?` allows a command only if `arguments_are_safe` also holds, which is
what lets the person write `git log *` or `find *` without allowing the dangerous forms.

The command is split into words the way the shell would. Programs fall into three groups:

- With a checker (`git`, `find`, `sed`, `rg`, `gh`, `sort`): the arguments must pass it. Checkers
  take what they know to be harmless (git) or refuse what they know to be dangerous (the rest).
  Long options must be spelled in full: git and GNU tools accept `--out` for `--output`, so an
  abbreviation of a refused option is refused, and for git an option that is not listed is. Any
  `$`, and any word the shell would expand (an unquoted `*`, `?`, `[`, `{`, a leading `~`), is
  refused, because it can turn into an option the checker never saw.
- That run whatever their arguments name (`xargs`, `env`, `sh`, `python3`, `tar`, ...): never
  allowed by a wildcard; write the exact command.
- Everything else: unchanged, the whole-command glob decides.

Exact rules (no wildcard) are not looked at here: they allow what the person wrote.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
_SHELL_EXPANDS = "*?[{"


@dataclass(frozen=True)
class _Word:
    text: str
    expands: bool  # an unquoted character the shell would expand or treat as a comment


def arguments_are_safe(command: str) -> bool:
    """May a rule with a wildcard allow this command? Call it only for a command that has no
    shell control syntax (`has_shell_control`)."""
    words = _split(command)
    if not words:
        return False
    program = words[0]
    if program.expands or _ASSIGNMENT.match(program.text):
        return False  # `GIT_CONFIG_COUNT=0 git log`, `g[i]t log`: not what the rule names
    name = os.path.basename(program.text)
    if name in _NEVER:
        return False
    checker = _CHECKERS.get(name)
    if checker is None:
        return True
    if any(w.expands or "$" in w.text for w in words):
        return False
    return checker([w.text for w in words[1:]])


def _split(command: str) -> list[_Word]:
    """Split like the shell, remembering which words the shell would still rewrite. Needs a
    command with no control syntax; an unterminated quote ends the last word."""
    words: list[_Word] = []
    text: list[str] = []
    expands = False
    started = False  # a word is open (`''` is an empty word)
    quote = ""
    i = 0
    while i < len(command):
        c = command[i]
        if quote == "'":
            if c == "'":
                quote = ""
            else:
                text.append(c)
        elif quote == '"':
            if c == '"':
                quote = ""
            elif c == "\\" and i + 1 < len(command) and command[i + 1] in '"\\$`\n':
                if command[i + 1] == "\n":
                    expands = True  # a line continuation joins what the checker saw apart
                else:
                    text.append(command[i + 1])
                i += 1
            else:
                text.append(c)
        elif c in " \t":
            if started:
                words.append(_Word("".join(text), expands))
                text, expands, started = [], False, False
        else:
            started = True
            if c == "\\" and i + 1 < len(command):
                if command[i + 1] in "\n\r":
                    expands = True
                else:
                    text.append(command[i + 1])
                i += 1
            elif c in "'\"":
                quote = c
            else:
                # `~` expands at the start of a word and after `=` or `:`; `#` starts a comment.
                if (
                    c in _SHELL_EXPANDS
                    or (c in "~#" and not text)
                    or (c == "~" and text[-1] in "=:")
                ):
                    expands = True
                text.append(c)
        i += 1
    if quote:
        expands = True
    if started:
        words.append(_Word("".join(text), expands))
    return words


def _refused(
    args: Iterable[str], long_options: frozenset[str] = frozenset(), short_letters: str = ""
) -> bool:
    """Is any argument one of the refused options, or an abbreviation of a refused long option
    (`--out` for `--output`), or a short option bundle holding a refused letter? After a bare
    `--` the rest are not options."""
    for arg in args:
        if arg == "--":
            return False
        if arg.startswith("--"):
            name = arg[2:].split("=", 1)[0]
            if any(refused.startswith(name) for refused in long_options):
                return True
        elif arg.startswith("-") and any(letter in arg[1:] for letter in short_letters):
            return True
    return False


# git: only what is known to be harmless, in full spelling.
#
# What the git checker is about: git reads settings from the repository (`.git/config`) and its
# attributes, and a repository can name programs there that run on a plain `git diff` (an
# external diff driver) or `git show`, `git log -S` (a textconv filter). `GIT_CONFIG_COUNT` in
# the Tool's environment turns off the settings git has one name for (`core.fsmonitor`,
# `core.hooksPath`, ...), but not the per-file drivers, so any option that shows a patch or
# searches one is left out, and a command that would show a patch by default (`diff`, `show`)
# is allowed only when an option picks a patch-free output or both drivers are switched off.

_NO_PATCH_OUTPUT = frozenset(
    {
        "stat",
        "shortstat",
        "numstat",
        "dirstat",
        "name-only",
        "name-status",
        "raw",
        "summary",
        "check",
        "quiet",
        "no-patch",
    }
)
_DRIVERS_OFF = frozenset({"no-ext-diff", "no-textconv"})
_COLOR = frozenset({"no-color", "color"})
_LOG_FORMAT = frozenset(
    {
        "oneline",
        "decorate",
        "no-decorate",
        "abbrev-commit",
        "no-abbrev-commit",
        "abbrev",
        "date",
        "format",
        "pretty",
    }
)


@dataclass(frozen=True)
class _Git:
    long: frozenset[str]
    short: re.Pattern[str]
    patch_by_default: bool = False
    positional_needs: str = ""  # a long option that must be present for any non-option word

    def accepts(self, args: list[str]) -> bool:
        seen: set[str] = set()
        positional = False
        for index, arg in enumerate(args):
            if arg == "--":
                positional = positional or index + 1 < len(args)
                break
            if arg.startswith("--"):
                name = arg[2:].split("=", 1)[0]
                if name not in self.long:
                    return False
                seen.add(name)
            elif arg.startswith("-") and arg != "-":
                if not self.short.fullmatch(arg):
                    return False
                if arg == "-s":
                    seen.add("no-patch")
            else:
                positional = True
        if self.positional_needs and positional and self.positional_needs not in seen:
            return False
        if self.patch_by_default:
            return bool(seen & _NO_PATCH_OUTPUT) or seen >= _DRIVERS_OFF
        return True


_SELECT = frozenset(
    {"all", "branches", "tags", "remotes", "first-parent", "merges", "no-merges", "reverse"}
)
_GIT = {
    "status": _Git(
        frozenset(
            {
                "short",
                "branch",
                "porcelain",
                "long",
                "ignored",
                "untracked-files",
                "no-renames",
                "renames",
                "ignore-submodules",
                "show-stash",
                "ahead-behind",
                "no-ahead-behind",
                "column",
                "no-column",
            }
        ),
        re.compile(r"-(?:[sbz]+|u(?:no|normal|all)?)"),
    ),
    "log": _Git(
        _NO_PATCH_OUTPUT
        | _LOG_FORMAT
        | _COLOR
        | _SELECT
        | {
            "graph",
            "since",
            "until",
            "after",
            "before",
            "author",
            "committer",
            "grep",
            "all-match",
            "invert-grep",
            "regexp-ignore-case",
            "max-count",
            "skip",
            "follow",
            "relative-date",
            "topo-order",
            "date-order",
            "author-date-order",
            "left-right",
            "cherry-pick",
            "boundary",
            "parents",
            "children",
            "no-walk",
            "diff-filter",
        },
        re.compile(r"-(?:\d+|n\d*|i)"),
    ),
    "diff": _Git(
        _NO_PATCH_OUTPUT
        | _DRIVERS_OFF
        | _COLOR
        | {
            "cached",
            "staged",
            "no-renames",
            "diff-filter",
            "relative",
            "ignore-space-change",
            "ignore-all-space",
            "merge-base",
            "exit-code",
            "abbrev",
        },
        re.compile(r"-[swbz]"),
        patch_by_default=True,
    ),
    "show": _Git(
        _NO_PATCH_OUTPUT
        | _DRIVERS_OFF
        | _COLOR
        | _LOG_FORMAT
        | {"no-renames", "diff-filter", "relative", "ignore-space-change", "ignore-all-space"},
        re.compile(r"-[swbz]"),
        patch_by_default=True,
    ),
    # Plain `git branch name` creates a branch: words are patterns only after `--list`.
    "branch": _Git(
        frozenset({"all", "remotes", "verbose", "list", "show-current", "no-column", "abbrev"})
        | _COLOR,
        re.compile(r"-[arv]+"),
        positional_needs="list",
    ),
}


def _git(args: list[str]) -> bool:
    # An option before the subcommand (`-c`, `-C`, `--git-dir`, `--work-tree`, `--exec-path`,
    # `-p`) changes what git reads or runs.
    if not args or args[0] not in _GIT:
        return False
    return _GIT[args[0]].accepts(args[1:])


# The rest refuse what is known to run or write.

_FIND_REFUSED = frozenset(
    {"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls"}
)


def _find(args: list[str]) -> bool:
    return not any(arg in _FIND_REFUSED for arg in args)


_SED_PRINT = re.compile(r"\d+(?:,\d+)?p")


def _sed(args: list[str]) -> bool:
    # Only `sed -n 5p` and `sed -n 5,9p`, on files: the other commands include `e`, `w`, `r`.
    return (
        len(args) >= 2
        and args[0] == "-n"
        and _SED_PRINT.fullmatch(args[1]) is not None
        and not any(arg.startswith("-") for arg in args[2:])
    )


_RG_LONG = frozenset({"pre", "pre-glob", "hostname-bin", "search-zip"})


def _rg(args: list[str]) -> bool:
    return not _refused(args, _RG_LONG, "z")


_SORT_LONG = frozenset({"output", "compress-program", "temporary-directory"})


def _sort(args: list[str]) -> bool:
    return not _refused(args, _SORT_LONG, "oT")


# gh talks to the host named by `--hostname`, `-R HOST/OWNER/REPO`, or a URL or
# `HOST/OWNER/REPO` argument, and owner and repo names are a channel to that host.
_OWNER_REPO = re.compile(r"[\w.-]+/[\w.-]+")
_GH_REFUSED = frozenset(
    {"api", "alias", "auth", "extension", "config", "secret", "ssh-key", "gpg-key", "codespace"}
)
_GH_HOST_LONG = frozenset({"hostname"})


def _gh(args: list[str]) -> bool:
    subcommand: str | None = None
    repo_next = False
    for arg in args:
        repo: str | None = None
        if repo_next:
            repo, repo_next = arg, False
        elif arg in ("-R", "--repo"):
            repo_next = True
        elif arg.startswith("-R") and not arg.startswith("--"):
            repo = arg[2:]
        elif arg.startswith("--repo="):
            repo = arg.partition("=")[2]
        else:
            if not arg.startswith("-"):
                subcommand = subcommand or arg
            if "://" in arg or _host_qualified(arg):
                return False
        if repo is not None and _OWNER_REPO.fullmatch(repo) is None:
            return False
    return not repo_next and subcommand not in _GH_REFUSED and not _refused(args, _GH_HOST_LONG)


def _host_qualified(word: str) -> bool:
    """`example.com/owner/repo`: more than one `/` in a word that is not a path."""
    return word.count("/") >= 2 and not word.startswith((".", "/", "~", "-"))


_CHECKERS: dict[str, Callable[[list[str]], bool]] = {
    "git": _git,
    "find": _find,
    "sed": _sed,
    "rg": _rg,
    "sort": _sort,
    "gh": _gh,
}

# Run what their arguments name, or interpret them as a program.
_NEVER = frozenset(
    {
        "xargs",
        "env",
        "sh",
        "bash",
        "zsh",
        "dash",
        "ksh",
        "fish",
        "sudo",
        "doas",
        "su",
        "nohup",
        "nice",
        "time",
        "timeout",
        "watch",
        "setsid",
        "stdbuf",
        "exec",
        "eval",
        "command",
        "builtin",
        "source",
        ".",
        "python",
        "python3",
        "perl",
        "ruby",
        "node",
        "awk",
        "gawk",
        "make",
        "tar",
    }
)
