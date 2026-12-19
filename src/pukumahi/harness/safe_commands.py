"""Argument-aware checks for bash rules with a wildcard (#21).

`has_shell_control` stops a command from chaining, but a single program can still run or write
things through its own arguments: `find . -exec sh -c ... \\;`, `git log --output=f`,
`rg --pre cmd`, `sed ... e`, `xargs`, `gh issue list -R example.com/a/b` (which sends the request
to that host). So a rule with a `*` or `?` allows a command only if `arguments_are_safe` also
holds, which is what lets the person write `git log *` or `find *` without allowing the dangerous
forms. The per-program shape (refuse what is known to run or write, reduce `sed` to one form)
follows OpenAI Codex's `is_safe_command`. This module is the one place that says which programs
and options are covered; the docs and the template point here.

The command is split into words the way the shell would. Programs fall into three groups:

- With a checker (`_CHECKERS`: `git`, `find`, `sed`, `rg`, `gh`, `sort`): the arguments must pass
  it. `git` and `sed` accept only what is known to be harmless; `find`, `rg`, `sort` and `gh`
  refuse what is known to run, write or reach another host. `git` must also be the plain word,
  not a path (`/usr/bin/git`, `./git`): only the `git` the shell finds on PATH is the Tool's
  guard against content filters (ADR 0009). Long options must be spelled in
  full: git and GNU tools accept `--out` for `--output`, so an abbreviation of a refused option
  is refused, and for git an option that is not listed is. Any `$`, and any word the shell would
  rewrite (an unquoted `*`, `?`, `[`, `{`, a leading `~`), is refused, because it can turn into
  an option the checker never saw.
- That run whatever their arguments name (`_RUN_THEIR_ARGUMENTS`: `xargs`, `env`, `sh`,
  `python3`, `tar`, ...): never allowed by a wildcard; write the exact command.
- Everything else: unchanged, the whole-command glob decides.

Exact rules (no wildcard) are not looked at here: they allow what the person wrote.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
_SHELL_EXPANDS = "*?[{"


@dataclass(frozen=True)
class _Word:
    text: str
    rewritten: bool  # an unquoted character the shell would still rewrite, or a comment `#`


def arguments_are_safe(command: str) -> bool:
    """May a rule with a wildcard allow this command? Call it only for a command that has no
    shell control syntax (`has_shell_control`)."""
    words = _split(command)
    if not words:
        return False
    program = words[0]
    if program.rewritten or _ASSIGNMENT.match(program.text):
        return False  # `GIT_CONFIG_COUNT=0 git log`, `g[i]t log`: not what the rule names
    name = os.path.basename(program.text)
    if name == "git" and program.text != "git":
        return False  # only the `git` the shell finds on PATH is the Tool's guard (ADR 0009)
    if name in _RUN_THEIR_ARGUMENTS:
        return False
    checker = _CHECKERS.get(name)
    if checker is None:
        return True
    if any(w.rewritten or "$" in w.text for w in words):
        return False
    return checker([w.text for w in words[1:]])


# Programs whose commands have a subcommand a rule can be written over ("always allow
# `gh issue list *`"): how many leading words name it. Only programs with a checker are here,
# because the checker is what keeps the wildcard from allowing the dangerous arguments.
_SUBCOMMAND_WORDS = {"git": 1, "gh": 2}
_SUBCOMMAND = re.compile(r"[a-z][a-z-]*")
# A `gh` verb that only reads. `gh issue create *` would let every later command create, and
# `gh issue close *` close, whatever the check says about the host: those stay exact rules.
_GH_READ_VERBS = frozenset({"list", "view", "status", "diff", "checks"})
# The `gh` nouns a rule is offered for: the objects of a repository. Not an open pattern: `foo`
# can be an extension or an alias, which runs whatever it was installed to run, and `gh auth
# status *` would allow `--show-token`.
_GH_NOUNS = frozenset({"issue", "pr", "repo", "run", "release", "workflow", "label"})


def subcommand_words(command: str) -> list[str] | None:
    """The words that name what the command does (`["gh", "issue", "list"]`, `["git", "log"]`)
    when a rule `<those words> *` could stand for it, else None. Only a plain `git` or `gh`
    followed by its subcommand words (no option before them): for `git` a subcommand the git
    checker knows, for `gh` one of its nouns and a read verb; and the checker accepts the whole
    command. The caller still has to match the resulting pattern against the command and check
    `has_shell_control` (this one needs a command with no control syntax)."""
    words = _split(command)
    if not words or words[0].rewritten:
        return None
    program = words[0].text
    count = _SUBCOMMAND_WORDS.get(program)
    if count is None or len(words) <= count:
        return None
    named = [w.text for w in words[: count + 1]]
    if not all(_SUBCOMMAND.fullmatch(w) for w in named[1:]):
        return None
    if program == "git":
        known = named[1] in _GIT
    else:
        known = named[1] in _GH_NOUNS and named[2] in _GH_READ_VERBS
    if not known:
        return None
    return named if arguments_are_safe(command) else None


def _split(command: str) -> list[_Word]:
    """Split like the shell, remembering which words the shell would still rewrite. Needs a
    command with no control syntax; an unterminated quote ends the last word."""
    words: list[_Word] = []
    text: list[str] = []
    rewritten = False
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
                    rewritten = True  # a line continuation joins what the checker saw apart
                else:
                    text.append(command[i + 1])
                i += 1
            else:
                text.append(c)
        elif c in " \t":
            if started:
                words.append(_Word("".join(text), rewritten))
                text, rewritten, started = [], False, False
        else:
            started = True
            if c == "\\" and i + 1 < len(command):
                if command[i + 1] in "\n\r":
                    rewritten = True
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
                    rewritten = True
                text.append(c)
        i += 1
    if quote:
        rewritten = True
    if started:
        words.append(_Word("".join(text), rewritten))
    return words


def _long_name(arg: str) -> str:
    """`output` for `--output=file`."""
    return arg[2:].partition("=")[0]


def _refused(
    args: Iterable[str], long_options: frozenset[str] = frozenset(), short_letters: str = ""
) -> bool:
    """Is any argument one of the refused options, or an abbreviation of a refused long option
    (`--out` for `--output`), or a short option bundle holding a refused letter? A bare `--` ends
    nothing: it may be the value of the option before it (`rg -e -- --pre=cmd`), so what comes
    after is still read as options."""
    for arg in args:
        if arg == "--":
            continue
        if arg.startswith("--"):
            name = _long_name(arg)
            if any(refused.startswith(name) for refused in long_options):
                return True
        elif arg.startswith("-") and any(letter in arg[1:] for letter in short_letters):
            return True
    return False


# git: only what is known to be harmless, in full spelling.
#
# What the git checker is about: git reads settings from the repository (`.git/config`) and its
# attributes, and a repository can name programs there that run on a plain `git diff` (an
# external diff driver) or `git show`, `git log -S` (a textconv filter). The Tool's environment
# turns off the settings git has a fixed name for (`core.fsmonitor`, `core.hooksPath`,
# `gpg.program`, ...) and, through the `git` first on its PATH (`runner/git_guard.py`), the content
# filters the repository defines; that one is found only by the plain word `git`, so a path to
# git (`/usr/bin/git`, `./git`) is refused. Not the per-file diff drivers, so any option that
# shows a patch or searches one is left out, and a command that would show a patch by default
# (`diff`, `show`) is allowed only when an option picks a patch-free output or both drivers are
# switched off.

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
_FORMATS = frozenset({"format", "pretty"})
_LOG_FORMAT = (
    frozenset(
        {
            "oneline",
            "decorate",
            "no-decorate",
            "abbrev-commit",
            "no-abbrev-commit",
            "abbrev",
            "date",
        }
    )
    | _FORMATS
)


@dataclass(frozen=True)
class _Git:
    long: frozenset[str]
    short: re.Pattern[str]
    patch_by_default: bool = False
    positional_needs: str = ""  # a long option that must be present for any non-option word
    short_means: Mapping[str, str] = field(default_factory=dict)  # letter -> long option it is

    def accepts(self, args: list[str]) -> bool:
        seen: set[str] = set()
        positional = False
        for index, arg in enumerate(args):
            if arg == "--":
                positional = positional or index + 1 < len(args)
                break
            if arg.startswith("--"):
                name = _long_name(arg)
                if name not in self.long:
                    return False
                if name in _FORMATS and "%G" in arg:
                    return False  # a signature placeholder runs the program for `gpg.program`
                seen.add(name)
            elif arg.startswith("-") and arg != "-":
                if not self.short.fullmatch(arg):
                    return False
                seen.update(self.short_means[c] for c in arg[1:] if c in self.short_means)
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
        short_means={"s": "no-patch"},
    ),
    "show": _Git(
        _NO_PATCH_OUTPUT
        | _DRIVERS_OFF
        | _COLOR
        | _LOG_FORMAT
        | {"no-renames", "diff-filter", "relative", "ignore-space-change", "ignore-all-space"},
        re.compile(r"-[swbz]"),
        patch_by_default=True,
        short_means={"s": "no-patch"},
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
        elif arg.startswith("-R"):
            repo = arg[2:]
        elif arg.startswith("--repo="):
            repo = arg.partition("=")[2]
        elif arg.startswith("-") and not arg.startswith("--") and "R" in arg:
            return False  # `-cRhost/a/b`: bundled letters hide `-R`, or are its value (`-LR`)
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
_RUN_THEIR_ARGUMENTS = frozenset(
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
