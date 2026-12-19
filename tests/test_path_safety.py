"""Ticket #20: path globs skip dot-folders, and protected paths always ask for a write.

Driven through the client API (the Run parks on an Approval) and through the Permission gate
(`Permissions.check`) for the many spellings of a protected path.
"""

import os
from pathlib import Path
from typing import Any

import pytest

from pukumahi.client import AgentError
from pukumahi.harness.messages import ToolCall
from pukumahi.harness.permissions import Allowed, Ask, Permissions, Refused, Verdict
from pukumahi.harness.providers.fake import CallTool, Step
from tests.support import AgentHarness, eventually
from tests.test_approvals import _settled, write_file


@pytest.fixture(autouse=True)
def zero_trust(harness: AgentHarness) -> None:
    harness.require_approvals()


async def asked(harness: AgentHarness, *calls: Step) -> list[dict[str, Any]]:
    """Run one Thread whose model makes the calls in turn, approving once whatever asks.
    Returns the subject of each Approval, in order."""
    harness.provider.add(*calls)
    sent = await harness.client.send_message("go")
    subjects: list[dict[str, Any]] = []
    while True:
        await eventually(lambda: _settled(harness, sent.thread_id))
        pending = await harness.client.list_approvals(sent.thread_id)
        if not pending:
            return subjects
        subjects.append(pending[0].subject)
        await harness.client.answer_approval(pending[0].id, "once")


def summaries(subjects: list[dict[str, Any]]) -> list[str]:
    return [s["summary"] for s in subjects]


# Dot-folders: `*`, `?` and `**` do not match a name that starts with `.`


async def test_wildcards_do_not_match_dot_names_unless_the_pattern_names_the_dot(
    harness: AgentHarness,
) -> None:
    harness.write_permissions(
        '- tool: read\n  pattern: "**"\n'
        '- tool: write\n  pattern: "notes/*"\n'
        '- tool: write\n  pattern: "cfg/.*"\n'
        '- tool: write\n  pattern: "named/.cache/**"\n'
    )
    for name in ("a.txt", "src/.hidden/x.py", ".env", "src/.env"):
        write_file(harness, name)
    results = await asked(
        harness,
        CallTool("read", {"path": "a.txt"}, id="1"),  # allowed
        CallTool("read", {"path": "src/.hidden/x.py"}, id="2"),  # `**` skips `.hidden`
        CallTool("read", {"path": ".env"}, id="3"),  # and a dot-file at the top
        CallTool("read", {"path": "src/.env"}, id="4"),  # and one deeper
        CallTool("write", {"path": "notes/a.md", "content": "x"}, id="5"),  # allowed
        CallTool("write", {"path": "notes/.draft", "content": "x"}, id="6"),  # `*` skips `.`
        CallTool("write", {"path": "cfg/.local", "content": "x"}, id="7"),  # `.*` names the dot
        CallTool("write", {"path": "named/.cache/a/b", "content": "x"}, id="8"),  # names it
        CallTool("write", {"path": "named/a/.cache/b", "content": "x"}, id="9"),  # not at that spot
        "done",
    )
    assert summaries(results) == [
        "read src/.hidden/x.py",
        "read .env",
        "read src/.env",
        "write notes/.draft",
        "write named/a/.cache/b",
    ]


def test_each_wildcard_form_skips_dot_names_at_the_start_of_a_name(tmp_path: Path) -> None:
    patterns = {
        "*": ["a", "a.b", ".a", "a/b"],
        "?env": ["aenv", ".env"],
        "**/*.md": ["a.md", "x/a.md", "x/.y/a.md", ".x/a.md", ".md"],
        "x/**": ["x/a", "x/a/b", "x/.a", "x/a/.b", "x/a/.b/c"],
        "a**b": ["ab", "a.b", "a/b", "a/.b", "a.x/b"],
        ".*": [".env", ".git/config", "a/.env", ".."],
        "docs/.*/**": ["docs/.x/a", "docs/x/a"],
    }
    expected_allowed = {
        "*": ["a", "a.b"],
        "?env": ["aenv"],
        "**/*.md": ["a.md", "x/a.md"],
        "x/**": ["x/a", "x/a/b"],
        "a**b": ["ab", "a.b", "a/b", "a.x/b"],
        ".*": [".env"],
        "docs/.*/**": ["docs/.x/a"],
    }
    for pattern, paths in patterns.items():
        rules = tmp_path / "rules.yaml"
        rules.write_text(f'- tool: read\n  pattern: "{pattern}"\n')
        permissions = Permissions(rules, tmp_path)
        allowed = [
            p
            for p in paths
            if p != ".."
            and isinstance(permissions.check(ToolCall("1", "read", {"path": p})), Allowed)
        ]
        assert allowed == expected_allowed[pattern], pattern


async def test_always_allow_of_a_dot_file_adds_a_rule_that_names_it(harness: AgentHarness) -> None:
    write_file(harness, "src/.env", "KEY=1")
    harness.provider.add(CallTool("read", {"path": "src/.env"}, id="1"), "ok")
    async with harness.client.send_and_stream("go") as reply:
        await eventually(lambda: _pending(harness))
        [approval] = await harness.client.list_approvals()
        assert approval.subject["always_rule"] == {"tool": "read", "pattern": "src/.env"}
        await harness.client.answer_approval(approval.id, "always")
        await reply.result()
    # the rule works the next time
    assert await asked(harness, CallTool("read", {"path": "src/.env"}, id="2"), "again") == []


async def _pending(harness: AgentHarness) -> bool:
    return bool(await harness.client.list_approvals())


# Protected paths: a write always asks and cannot be allowed for good


@pytest.mark.parametrize(
    "path",
    [
        ".git/config",
        ".git/hooks/pre-commit",
        ".git",  # a worktree or submodule `.git` file
        "sub/repo/.git/config",
        ".vscode/settings.json",
        ".idea/workspace.xml",
        ".husky/pre-commit",
        ".devcontainer/devcontainer.json",
        ".devcontainer.json",
        ".github/workflows/ci.yml",
        ".claude/settings.json",
        ".cursor/mcp.json",
        ".codex/config.toml",
        ".config/git/config",
        ".cargo/config.toml",
        ".mcp.json",
        ".zshrc",
        ".bash_profile",
        ".profile",
        "agent/.envrc",
        ".npmrc",
        ".gitconfig",
        ".gitmodules",
        ".pre-commit-config.yaml",
        "package.json",
        "agent/web/package.json",
        "Makefile",
        "agent/GNUmakefile",
    ],
)
def test_a_write_to_a_protected_path_asks_even_with_rules_that_allow_it(
    tmp_path: Path, path: str
) -> None:
    rules = tmp_path / "rules.yaml"
    rules.write_text(
        '- tool: write\n  pattern: "**"\n'
        '- tool: write\n  pattern: ".*/**"\n'
        f"- tool: write\n  pattern: {_quoted(path)}\n"
    )
    verdict = Permissions(rules, tmp_path).check(ToolCall("1", "write", {"path": path}))
    assert isinstance(verdict, Ask)
    assert verdict.always is None  # there is no "always allow" for it
    assert "protected" in verdict.summary


def _quoted(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


@pytest.mark.parametrize(
    "path",
    [
        ".GIT/config",
        ".Git/Hooks/pre-commit",
        ".VSCODE/settings.json",
        ".vsCode/settings.json",
        "PACKAGE.JSON",
        "Package.json",
        "agent/MAKEFILE",
        "makefile",
        ".ZSHRC",
        ".EnvRC",
        ".GitHub/workflows/ci.yml",
        ".Config/Git/config",
        "./.git/config",
        "agent/../.git/config",
        "agent/./../.GIT/config",
        ".git/./config",
        ".git//config",
        ".v\u017fcode/settings.json",  # long s: the Mac folds it to `s`
        "Ma\u212aefile",  # Kelvin sign: the Mac folds it to `k`
    ],
)
def test_protected_paths_are_matched_case_insensitively_and_after_normalising(
    tmp_path: Path, path: str
) -> None:
    rules = tmp_path / "rules.yaml"
    rules.write_text('- tool: write\n  pattern: "**"\n')
    permissions = Permissions(rules, tmp_path)
    verdict = permissions.check(ToolCall("1", "write", {"path": path}))
    assert isinstance(verdict, Ask)
    assert verdict.always is None


def test_a_write_in_the_workspace_by_an_absolute_path_is_judged_the_same(tmp_path: Path) -> None:
    rules = tmp_path / "rules.yaml"
    rules.write_text('- tool: write\n  pattern: "**"\n')
    workspace = tmp_path / "ws"
    workspace.mkdir()
    permissions = Permissions(rules, workspace)

    def check(path: str) -> Verdict:
        return permissions.check(ToolCall("1", "write", {"path": path}))

    assert isinstance(check(str(workspace / ".GIT" / "config")), Ask)
    assert isinstance(check(str(workspace.resolve() / "Package.json")), Ask)
    assert isinstance(check(str(workspace / "notes.md")), Allowed)


def test_ordinary_writes_are_not_protected(tmp_path: Path) -> None:
    rules = tmp_path / "rules.yaml"
    rules.write_text('- tool: write\n  pattern: "**"\n')
    permissions = Permissions(rules, tmp_path)
    for path in (
        "notes.md",
        "agent/git/config",  # `git` alone is not `.git`
        "gitconfig",
        "package.json.bak",
        "my-package.json",
        "Makefile.md",
        "src/make/file",
        "config/git",  # `.config/git` needs the dot
    ):
        verdict = permissions.check(ToolCall("1", "write", {"path": path}))
        assert isinstance(verdict, Allowed), path


def test_reads_of_protected_paths_follow_the_rules_like_any_other_path(tmp_path: Path) -> None:
    """Reading `package.json` or `.git/config` runs nothing on the Mac, so a protected path is
    only a question for writes; a read is covered by the dot-folder rule for wildcards and by
    an explicit rule that names the path."""
    rules = tmp_path / "rules.yaml"
    rules.write_text(
        '- tool: read\n  pattern: "**"\n'
        '- tool: read\n  pattern: ".git/config"\n'
        '- tool: read\n  pattern: ".vscode/**"\n'
    )
    permissions = Permissions(rules, tmp_path)

    def check(path: str) -> Verdict:
        return permissions.check(ToolCall("1", "read", {"path": path}))

    assert isinstance(check("package.json"), Allowed)
    assert isinstance(check("Makefile"), Allowed)
    assert isinstance(check(".git/config"), Allowed)  # named in a rule
    assert isinstance(check(".vscode/settings.json"), Allowed)
    assert isinstance(check(".git/hooks/pre-commit"), Ask)  # no rule names it


async def test_a_protected_write_cannot_be_always_allowed(harness: AgentHarness) -> None:
    harness.write_permissions('- tool: write\n  pattern: "**"\n')
    original = harness.permissions_path.read_text()
    harness.provider.add(
        CallTool("write", {"path": ".vscode/settings.json", "content": "{}"}, id="1")
    )
    await harness.client.send_message("go")
    await eventually(lambda: _pending(harness))
    [approval] = await harness.client.list_approvals()

    assert approval.subject["always_rule"] is None
    assert "protected" in approval.subject["summary"]
    with pytest.raises(AgentError, match="cannot be always allowed"):
        await harness.client.answer_approval(approval.id, "always")
    assert harness.permissions_path.read_text() == original
    assert not (harness.workspace / ".vscode").exists()  # nothing ran

    await harness.client.answer_approval(approval.id, "once")  # once is the person's call
    await eventually(lambda: (harness.workspace / ".vscode/settings.json").exists())


async def test_a_protected_write_asks_every_time_through_the_client_api(
    harness: AgentHarness,
) -> None:
    harness.write_permissions(
        '- tool: write\n  pattern: "**"\n- tool: write\n  pattern: ".GIT/**"\n'
    )
    results = await asked(
        harness,
        CallTool("write", {"path": "ok.txt", "content": "x"}, id="1"),  # allowed
        CallTool("write", {"path": ".Git/config", "content": "x"}, id="2"),
        CallTool("write", {"path": "x/package.json", "content": "{}"}, id="3"),
        CallTool("write", {"path": "Makefile", "content": "all:"}, id="4"),
        "done",
    )
    assert [r["always_rule"] for r in results] == [None, None, None]
    assert [r["arguments"]["path"] for r in results] == [
        ".Git/config",
        "x/package.json",
        "Makefile",
    ]


# Links and the macOS bind mount


def _gate(tmp_path: Path, *, tool: str = "write") -> tuple[Path, Permissions]:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    rules = tmp_path / "rules.yaml"
    rules.write_text(f'- tool: {tool}\n  pattern: "**"\n')
    return workspace, Permissions(rules, workspace)


def _write(permissions: Permissions, path: str) -> Verdict:
    return permissions.check(ToolCall("1", "write", {"path": path}))


def test_a_link_to_a_protected_folder_does_not_hide_it(tmp_path: Path) -> None:
    workspace, permissions = _gate(tmp_path)
    (workspace / ".git").mkdir()
    (workspace / "agent").mkdir()
    (workspace / "agent" / "innocent").symlink_to("../.git")
    (workspace / "agent" / "hook").symlink_to("../.git/hooks/pre-commit")

    for path in ("agent/innocent/config", "agent/hook"):
        verdict = _write(permissions, path)
        assert isinstance(verdict, Ask) and verdict.always is None, path
    assert isinstance(_write(permissions, "agent/new.txt"), Allowed)


def test_a_protected_name_that_links_elsewhere_is_still_protected(tmp_path: Path) -> None:
    """What the Mac's editor opens is `.vscode/settings.json`, wherever the link leads."""
    workspace, permissions = _gate(tmp_path)
    (workspace / "agent" / "real").mkdir(parents=True)
    (workspace / ".vscode").symlink_to("agent/real")
    (workspace / "agent" / "package.json").symlink_to("real/x.json")

    for path in (".vscode/settings.json", "agent/real/../../.vscode/a", "agent/package.json"):
        verdict = _write(permissions, path)
        assert isinstance(verdict, Ask) and verdict.always is None, path
    # the folder it leads to is ordinary when reached by its own name
    assert isinstance(_write(permissions, "agent/real/x.txt"), Allowed)


def test_a_chain_of_links_is_followed_one_link_at_a_time(tmp_path: Path) -> None:
    workspace, permissions = _gate(tmp_path)
    (workspace / "agent" / "real").mkdir(parents=True)
    (workspace / ".idea").symlink_to("agent/real")
    (workspace / "agent" / "a").symlink_to("../.idea")  # a -> .idea -> agent/real
    (workspace / "b").symlink_to("agent/a")  # b -> a -> .idea -> agent/real

    for path in ("agent/a/x", "b/x", "b/../a/x"):
        verdict = _write(permissions, path)
        assert isinstance(verdict, Ask) and verdict.always is None, path


def test_a_link_by_an_absolute_target_inside_the_workspace_is_followed(tmp_path: Path) -> None:
    workspace, permissions = _gate(tmp_path)
    (workspace / ".husky").mkdir()
    (workspace / "agent").mkdir()
    (workspace / "agent" / "h").symlink_to(workspace.resolve() / ".husky")

    verdict = _write(permissions, "agent/h/pre-push")
    assert isinstance(verdict, Ask) and verdict.always is None


def test_a_link_loop_is_refused_not_a_crash(tmp_path: Path) -> None:
    workspace, permissions = _gate(tmp_path)
    os.symlink("b", workspace / "a")
    os.symlink("a", workspace / "b")

    assert isinstance(_write(permissions, "a/x"), Refused)


def test_a_very_long_chain_of_links_asks_rather_than_being_followed(tmp_path: Path) -> None:
    workspace, permissions = _gate(tmp_path)
    (workspace / "target").mkdir()
    previous = "target"
    for n in range(50):
        os.symlink(previous, workspace / f"l{n}")
        previous = f"l{n}"

    verdict = _write(permissions, "l49/x")
    assert isinstance(verdict, Ask) and verdict.always is None
    assert isinstance(_write(permissions, "l3/x"), Allowed)


def test_a_case_variant_link_name_is_protected_too(tmp_path: Path) -> None:
    workspace, permissions = _gate(tmp_path)
    (workspace / "agent" / "real").mkdir(parents=True)
    (workspace / ".GitHub").symlink_to("agent/real")

    verdict = _write(permissions, ".github/workflows/ci.yml")  # the Mac sees the same folder
    assert isinstance(verdict, Ask) and verdict.always is None


def test_an_absolute_path_through_another_name_for_the_workspace_is_judged_the_same(
    tmp_path: Path,
) -> None:
    workspace, permissions = _gate(tmp_path)
    (workspace / "agent" / "real").mkdir(parents=True)
    (workspace / ".vscode").symlink_to("agent/real")
    (tmp_path / "alias").symlink_to(workspace)  # a second name for the workspace folder

    for root in (workspace, tmp_path / "alias"):
        verdict = _write(permissions, str(root / ".vscode" / "settings.json"))
        assert isinstance(verdict, Ask) and verdict.always is None, root
    assert isinstance(_write(permissions, str(tmp_path / "alias" / "agent" / "new.txt")), Allowed)


def test_a_workspace_given_by_a_link_still_finds_the_names_in_an_absolute_path(
    tmp_path: Path,
) -> None:
    # `/tmp` is a link to `/private/tmp` on a Mac: the workspace as configured is not its real path.
    real, rules = tmp_path / "real", tmp_path / "rules.yaml"
    (real / "agent" / "real").mkdir(parents=True)
    (real / ".vscode").symlink_to("agent/real")
    (tmp_path / "ws").symlink_to(real)
    rules.write_text('- tool: write\n  pattern: "agent/**"\n')
    permissions = Permissions(rules, tmp_path / "ws")

    verdict = _write(permissions, str(tmp_path / "ws" / ".vscode" / "settings.json"))
    assert isinstance(verdict, Ask) and verdict.always is None
    assert isinstance(_write(permissions, str(tmp_path / "ws" / "agent" / "new.txt")), Allowed)
