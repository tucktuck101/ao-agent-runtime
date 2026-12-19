"""Ticket #21: a bash rule with a wildcard allows a command only if its arguments are harmless.

Driven through the permission gate (`Permissions.check`) with a rules file, as `permissions.yaml`
is used, and through the client API for the Approvals it asks. Each refused command below is a
way past a rule like `git log *` that the shell-control guard alone lets through.
"""

from pathlib import Path

import pytest
import yaml

from pukumahi.harness.messages import ToolCall
from pukumahi.harness.permissions import Permissions
from pukumahi.harness.providers.fake import CallTool
from tests.support import AgentHarness
from tests.test_approvals import asked_about

WILDCARDS = ["find *", "git *", "sed *", "rg *", "gh *", "sort *", "xargs *", "python3 *", "*"]


def gate(tmp_path: Path, *patterns: str) -> Permissions:
    rules = [{"tool": "bash", "pattern": p} for p in patterns]
    path = tmp_path / "permissions.yaml"
    path.write_text(yaml.safe_dump(rules))
    return Permissions(path, tmp_path)


def verdict(permissions: Permissions, command: str) -> str:
    return type(permissions.check(ToolCall("1", "bash", {"command": command}))).__name__


@pytest.mark.parametrize(
    "command",
    [
        "find . -name '*.py'",
        "find src -type f -newer a.txt",
        "git status",
        "git status --short --branch",
        "git log --oneline -5",
        "git log --author=bob --since=2.weeks --stat -- src",
        "git log --pretty=format:%h -n 3 main",
        "git diff --stat",
        "git diff --cached --name-only",
        "git diff --no-ext-diff --no-textconv HEAD~1",
        "git show --stat HEAD",
        "git show --no-patch --format=%B HEAD",
        "git branch -a",
        "git branch -vv",
        "git branch --list 'feat*'",
        "sed -n 5p notes.txt",
        "sed -n 3,9p notes.txt",
        "rg -n todo src",
        "rg -i 'fn main' -g '*.rs'",
        "sort -u names.txt",
        "gh issue list",
        "gh issue list -R owner/repo",
        "gh issue list --repo owner/repo --state open",
        "gh pr view 12 -Rowner/repo",
        "git log HEAD~2 a~b",
        "rg -n todo -- src",
        "sort -u -- names.txt",
        "gh issue view 1 -c",
    ],
)
def test_a_wildcard_rule_allows_arguments_that_pass_the_checker(
    tmp_path: Path, command: str
) -> None:
    assert verdict(gate(tmp_path, *WILDCARDS[:-3]), command) == "Allowed"


@pytest.mark.parametrize(
    "command",
    [
        # find runs or writes
        "find . -exec sh -c 'id' \\;",
        "find . -execdir rm '{}' +",
        "find . -ok rm '{}' \\;",
        "find . -okdir rm '{}' \\;",
        "find . -delete",
        "find . -fprint out.txt",
        "find . -fprintf out.txt '%p'",
        "find . -fls out.txt",
        "/usr/bin/find . -delete",
        # git: options that change what it reads, runs or writes
        "git -c core.pager=cat log",
        "git -C /tmp log",
        "git --git-dir=other/.git log",
        "git --work-tree=/ status",
        "git -p log",
        # only the `git` the shell finds on PATH is the Tool's guard
        "/usr/bin/git status",
        "./git status",
        "../bin/git log",
        "~/bin/git log",
        "git log --output=out.txt",
        "git log --output out.txt",
        "git log --out=out.txt",
        "git log --ou=out.txt",
        "git diff --output=out.txt --stat",
        "git log --ext-diff",
        "git log --ext",
        "git log --textconv",
        "git log -p",
        "git log -pn1",
        "git log -c",
        "git log -C",
        "git log --exec=id",
        "git diff --no-index /etc/passwd /dev/null",
        # git: patch output runs a repository's diff drivers (textconv, external diff)
        "git log -S needle",
        "git log -G needle",
        "git log -u",
        "git log --patch-with-stat",
        "git diff",
        "git diff HEAD~1",
        "git diff --no-textconv",
        "git show",
        "git show HEAD",
        "git show HEAD:a.bin",
        # git: a signature format runs the program the repository's config names (gpg.program)
        "git log --format=%GS",
        "git log --format='%G?'",
        "git log --pretty=format:%h%GG",
        "git show --no-patch --format=%GK HEAD",
        # git: subcommands that write, or are not on the list
        "git push",
        "git config core.fsmonitor 'id'",
        "git checkout main",
        "git branch newbranch",
        "git branch -D main",
        "git branch --delete main",
        "git branch -m new",
        "git branch --list -D",
        "git",
        "git --version",
        # sed runs or writes
        "sed -n 'w out.txt' notes.txt",
        "sed -n '1e id' notes.txt",
        "sed -n '1p;e' notes.txt",
        "sed -i s/a/b/ notes.txt",
        "sed s/a/b/e notes.txt",
        "sed 5p notes.txt",
        "sed -n 5p -i notes.txt",
        "sed -n",
        # rg runs a program
        "rg --pre ./x pattern",
        "rg --pre=./x pattern",
        "rg --pr ./x pattern",
        "rg --pre-glob '*.x' pattern",
        "rg --hostname-bin ./x pattern",
        "rg -z pattern",
        "rg -iz pattern",
        "rg --search-zip pattern",
        "rg --search pattern",
        "rg -e -- --pre=id x .",
        "rg -e -- --pre id x .",
        "rg --regexp -- -z x .",
        # sort writes or runs
        "sort -o out.txt in.txt",
        "sort -uo out.txt in.txt",
        "sort --output=out.txt in.txt",
        "sort --out out.txt in.txt",
        "sort --compress-program=id in.txt",
        "sort --random-source -- -o /tmp/pwn in.txt",
        # gh reaches another host
        "gh issue list -R example.com/a/b",
        "gh issue list --repo example.com/a/b",
        "gh issue list --repo=example.com/a/b",
        "gh issue list -Rexample.com/a/b",
        "gh issue view 1 -cRexample.com/a/b",
        "gh issue list -wRexample.com/a/b",
        "gh issue list -cR example.com/a/b",
        "gh issue list -R localhost/a/b",
        "gh issue list -R https://example.com/a/b",
        "gh issue list -R a",
        "gh issue list -R",
        "gh issue list --hostname example.com",
        "gh issue list --hostname=example.com",
        "gh issue list --host example.com",
        "gh issue view https://example.com/a/b/issues/1",
        "gh repo view example.com/a/b",
        "gh api repos/a/b",
        "gh api https://example.com/",
        "gh auth token",
        "gh alias set x '!id'",
        "gh extension install a/b",
        # a variable, or anything the shell expands, can become an option the checker never saw
        "git log $HOME",
        'git log "$X"',
        "git log '$X'",
        "git log --oneline $(id)",
        "git log ~/x",
        "git log a:~",
        "git log *",
        "git log --oneline ?",
        "git log [a-z]",
        "git log {a,b}",
        "git log #--output=x",
        "find . -name $PATTERN",
        "find . -name *.py",
        "git log \\\n--output=x",
        # what the rule names is not what runs
        "GIT_CONFIG_COUNT=0 git log --oneline",
        "FOO=1 find . -name x",
        "g[i]t log",
        "g?t log",
        "./git log --output=x",
        # programs that run what their arguments name
        "xargs rm",
        "xargs -a list sh",
        "python3 -c 'print(1)'",
        "tar xf a.tar --to-command id",
        "sh -c id",
        "/bin/sh -c id",
        "env git log",
        "time git log",
        "nohup git log",
    ],
)
def test_a_wildcard_rule_asks_about_arguments_that_can_run_or_write_or_reach_a_host(
    tmp_path: Path, command: str
) -> None:
    assert verdict(gate(tmp_path, *WILDCARDS), command) == "Ask"


@pytest.mark.parametrize(
    "command",
    [
        # git settings are read when a command starts, so a command that writes a filter or a
        # driver into a config and then runs git is not covered by the environment: it must not
        # be one an existing rule allows
        "git config filter.x.clean 'sh run.sh' && git status",
        "git config --file sub/.git/config filter.x.clean 'sh run.sh'; git status",
        "git status; git config filter.x.clean 'sh run.sh'",
        "echo '[filter \"x\"]' >> .git/modules/sub/config && git status",
        "echo 'sh run.sh' | git config --file .git/config --add filter.x.clean && git status",
        "git -c filter.x.clean='sh run.sh' status",
        "git status > .git/config",
        "git submodule update --init --recursive",
        "git submodule foreach 'git config filter.x.clean id'",
        "git clone --recurse-submodules https://example.com/a/b.git",
        "git remote add -f x ../y",
        # git runs `git diff` in a changed submodule and the options do not reach it
        "git diff --stat --submodule=diff",
        "git diff --no-ext-diff --no-textconv --submodule=diff",
        "git log --stat --submodule=log",
        "git show --no-patch --submodule=diff",
        "git status --recurse-submodules",
    ],
)
def test_a_command_that_changes_git_settings_or_looks_into_submodules_asks(
    tmp_path: Path, command: str
) -> None:
    permissions = gate(tmp_path, *WILDCARDS, "git status", "git diff --stat")
    assert verdict(permissions, command) == "Ask"


@pytest.mark.parametrize(
    "command", ["echo $HOME", "cat notes*.txt", "ls -la ~", "head -n 3 a.txt", "wc -l *.py"]
)
def test_a_wildcard_rule_for_other_programs_is_judged_by_the_glob_as_before(
    tmp_path: Path, command: str
) -> None:
    permissions = gate(tmp_path, "echo *", "cat *", "ls *", "head *", "wc *")
    assert verdict(permissions, command) == "Allowed"


@pytest.mark.parametrize(
    "command",
    [
        "find . -delete",
        "git log --output=out.txt",
        "gh issue list -R example.com/a/b",
        "xargs rm",
        "git log $(id)",
        "git log; rm x",
    ],
)
def test_an_exact_rule_allows_exactly_that_command_whatever_its_arguments(
    tmp_path: Path, command: str
) -> None:
    permissions = gate(tmp_path, command)
    assert verdict(permissions, command) == "Allowed"
    assert verdict(permissions, command + " ") == "Ask"
    assert verdict(permissions, command + " more") == "Ask"


async def test_the_person_sees_an_approval_for_what_a_wildcard_does_not_cover(
    harness: AgentHarness,
) -> None:
    harness.require_approvals()
    harness.write_permissions(
        '- tool: bash\n  pattern: "git log *"\n'
        '- tool: bash\n  pattern: "find *"\n'
        '- tool: bash\n  pattern: "gh issue list -R example.com/a/b"\n'
    )
    asked = await asked_about(
        harness,
        CallTool("bash", {"command": "git log --oneline"}, id="1"),  # allowed
        CallTool("bash", {"command": "git log --output=out.txt"}, id="2"),
        CallTool("bash", {"command": "find . -name '*.md'"}, id="3"),  # allowed
        CallTool("bash", {"command": "find . -delete"}, id="4"),
        CallTool("bash", {"command": "gh issue list -R example.com/a/b"}, id="5"),  # exact rule
        CallTool("bash", {"command": "gh issue list -R example.com/a/c"}, id="6"),
        "done",
    )
    assert asked == [
        "bash: git log --output=out.txt",
        "bash: find . -delete",
        "bash: gh issue list -R example.com/a/c",
    ]
