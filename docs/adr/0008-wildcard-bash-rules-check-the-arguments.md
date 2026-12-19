# A bash rule with a wildcard allows a command only if its arguments are harmless

A `bash` Permission is a glob over the whole command, guarded by `has_shell_control` against chaining. That guard does not stop one program from running or writing things through its own arguments: `find . -exec sh -c … \;`, `find . -delete`, `git -c core.pager=… log`, `git log --output=f`, `rg --pre cmd`, `sed … e`, `xargs`, and `gh issue list -R example.com/a/b` (which sends the request, with the owner and repo names, to that host). Claude Code's CVE-2025-66032 and Trail of Bits' prompt-injection-to-RCE write-up are this class.

A rule with a `*` or `?` now also has to pass `safe_commands.arguments_are_safe`, after the glob and the shell-control guard. The command is split into words as the shell would, and the first word picks one of three treatments:

- **A checker** (`git`, `find`, `sed`, `rg`, `gh`, `sort`): the arguments must pass it. The checkers for the program that is mostly harmless (`find`, `rg`, `sort`, `gh`) refuse what is known to run or write; the one for `git` and the one for `sed` accept only what is known to be harmless. Long options must be spelled in full (git and GNU tools accept `--out` for `--output`): an abbreviation of a refused option is refused, and for git an option not on the list is. Any `$`, and any word the shell would still expand (an unquoted `*`, `?`, `[`, `{`, or a leading `~`, a line continuation, a word starting with `#`), fails, because it could become an option the checker never saw. A leading `NAME=value`, or a program word the shell would expand (`g[i]t`), fails (`GIT_CONFIG_COUNT=0 git log` would undo the next point).
- **Runs what its arguments name** (`xargs`, `env`, `sh`, `python3`, `tar`, `awk`, `time`, …): never matches a wildcard; the person writes the exact command.
- **Anything else**: the glob alone decides, as before.

An exact rule (no `*` or `?`) is not looked at: it allows what the person wrote, even `find . -delete`.

Two more points a person reading `permissions.yaml` would not guess:

- **`git diff` and `git show` show a patch by default, and a patch runs a repository's diff programs** (`diff.<name>.command` and `diff.<name>.textconv` from `.git/config` plus `.gitattributes`; `git log -S` and `-G` run textconv too, observed with git 2.39). Those have no fixed key to turn off. So they match a wildcard only with an option that asks for no patch (`--stat`, `--name-only`, …) or with `--no-ext-diff --no-textconv`; the template's `git diff` rule is now the second form. The issue's `-p` is covered by the git list (patch and pickaxe options are not on it).
- **The Tool environment turns off the git settings that have one name**, through `GIT_CONFIG_COUNT` (command scope, which outranks every file): `core.fsmonitor=false`, `core.hooksPath=/dev/null`, `core.pager=cat` (the fix pattern of GHSA-6hqx-gqrx-c5r2). `diff.external=` from that advisory is left out: git reads an empty value as the program to run, so every `git diff` fails with "cannot run". It is the Agent's own `GIT_CONFIG_*` settings that come first; the three are added after them.

## Considered Options

- **Deny by default for every program** (a wildcard allows only programs that have a checker). Rejected: it would change what `echo *`, `cat *` or `ls *` in an operator's file mean; the issue is about the programs where arguments run or write code.
- **A denylist of options for `git`** (the issue's `-c -C -p --git-dir --work-tree --output --ext-diff --textconv --exec`). Rejected for git alone: `-S`, `-G`, `-u`, `--patch-with-stat` and `git show` run textconv without any of those, so a denylist misses them. The others stay denylists because their dangerous options are a closed set.
- **Force `--no-ext-diff --no-textconv` on the command.** Rejected: the command that runs must be the one that was approved, byte for byte.
- **Run git with the repository config off.** Not possible with an environment variable (`GIT_CONFIG_NOSYSTEM` and `GIT_CONFIG_GLOBAL` only cover the other two files), and a wrapper script around git is more machinery than the option check.

## Consequences

Some wildcard rules in an operator's file narrow: `git *` no longer matches `git push` or `git -c …`; `find *` no longer `-delete`; `sed *` only the `-n 5p` form; `git diff *` only with the patch-free options. The person sees an Approval for the rest. A wildcard rule for a program with no checker is still all of its arguments, which the template's comments say.
