"""Ticket #24: "always allow" can write a subcommand pattern, when that is safe.

The exact "always allow" (`always`) is unchanged. For a command whose program has a subcommand
(`gh issue list --limit 100`, `git log --oneline`) the Approval also offers `always_pattern`:
the program and subcommand followed by `*` (`gh issue list *`), shown to the person before they
choose. It is offered only if the #21 checker accepts that wildcard form for the command and
the command has no shell control; never for a write to a protected path. Driven through the
permission gate, the client API, the CLI and the full-screen CLI.
"""

from pathlib import Path

import pytest

from pukumahi.client import AgentError
from pukumahi.harness.messages import ToolCall
from pukumahi.harness.permissions import Allowed, Ask, Permissions
from pukumahi.harness.providers.fake import CallTool
from tests.support import AgentHarness, eventually
from tests.test_approvals import next_approval, pending_count, rules
from tests.test_tui import approval_prompts, inbox_shows, open_cli, reply_texts


def offered(tmp_path: Path, tool: str, arguments: dict[str, str]) -> str | None:
    """The pattern the gate would offer for the call, with no rules at all."""
    permissions = Permissions(tmp_path / "permissions.yaml", tmp_path)
    verdict = permissions.check(ToolCall("1", tool, arguments))
    assert isinstance(verdict, Ask)
    return verdict.always_pattern.pattern if verdict.always_pattern else None


def offered_for(tmp_path: Path, command: str) -> str | None:
    return offered(tmp_path, "bash", {"command": command})


@pytest.mark.parametrize(
    ("command", "pattern"),
    [
        ("gh issue list --limit 100", "gh issue list *"),
        ("gh issue list -R tucktuck101/pukumahi --json number,title", "gh issue list *"),
        ("gh pr view 12 --comments", "gh pr view *"),
        ("gh pr checks 12", "gh pr checks *"),
        ("git log --oneline -5", "git log *"),
        ("git status --short", "git status *"),
        ("git diff --stat", "git diff *"),
        ("git diff --no-ext-diff --no-textconv", "git diff *"),
        ("git branch --list", "git branch *"),
    ],
)
def test_a_pattern_is_offered_from_the_program_and_its_subcommand(
    tmp_path: Path, command: str, pattern: str
) -> None:
    assert offered_for(tmp_path, command) == pattern


@pytest.mark.parametrize(
    "command",
    [
        "gh issue list --limit 100",
        "gh pr view 12 --comments",
        "git log --oneline -5",
        "git status --short",
        "git diff --stat",
        "git branch --list",
    ],
)
def test_the_offered_pattern_allows_the_command_it_was_offered_for(
    tmp_path: Path, command: str
) -> None:
    permissions = Permissions(tmp_path / "permissions.yaml", tmp_path)
    verdict = permissions.check(ToolCall("1", "bash", {"command": command}))
    assert isinstance(verdict, Ask) and verdict.always_pattern is not None
    permissions.append(verdict.always_pattern)

    assert isinstance(permissions.check(ToolCall("1", "bash", {"command": command})), Allowed)


@pytest.mark.parametrize(
    "command",
    [
        # the checker refuses the command, so it would refuse the wildcard form
        "git push origin main",
        "git diff",
        "git log --output=f",
        "git -c core.pager=x log",
        "git branch newbranch",
        "/usr/bin/git log",
        "GIT_CONFIG_COUNT=0 git log",
        "git log $HOME",
        "gh api /user",
        "gh issue list -R example.com/a/b",
        "gh issue list https://example.com/a",
        # a wildcard would allow every argument of a command that changes things
        "gh issue create --title x",
        "gh pr merge 5",
        "gh issue close 5",
        # shell control: the wildcard form never matches
        "gh issue list 2>&1 | head -60",
        "git log; rm x",
        "git log && git push",
        "git log $(whoami)",
        "git log `whoami`",
        "git log\ngit push",
        "git log > out.txt",
        # a bare subcommand has no argument for the `*` to match: the pattern would miss it
        "gh issue list",
        "gh pr checks",
        "git status",
        "git branch",
        # `gh` nouns are a closed list: an extension or alias can be called `foo`, and
        # `gh auth status --show-token` would print the token
        "gh foo list --limit 5",
        "gh auth status --show-token",
        "gh alias list --x",
        "gh extension list --x",
        "gh config list --x",
        # no subcommand to build a pattern from
        "ls -la",
        "cat notes.txt",
        "find . -name '*.py'",
        "rg needle",
        "curl https://example.com",
        "echo hi",
        "env gh issue list",
        "xargs git log",
        # the operator's file is not offered for good either
        "git log permissions.yaml",
    ],
)
def test_no_pattern_is_offered_when_the_wildcard_form_would_not_be_safe(
    tmp_path: Path, command: str
) -> None:
    assert offered_for(tmp_path, command) is None


@pytest.mark.parametrize("path", [".git/config", "package.json", ".envrc", "Makefile"])
def test_no_pattern_is_offered_for_a_write_to_a_protected_path(tmp_path: Path, path: str) -> None:
    permissions = Permissions(tmp_path / "permissions.yaml", tmp_path)
    verdict = permissions.check(ToolCall("1", "write", {"path": path, "content": "x"}))

    assert isinstance(verdict, Ask)
    assert verdict.always is None
    assert verdict.always_pattern is None


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [("write", {"path": "src/a.py", "content": "x"}), ("read", {"path": "docs/a.md"})],
)
def test_paths_are_not_always_pattern(tmp_path: Path, tool: str, arguments: dict[str, str]) -> None:
    assert offered(tmp_path, tool, arguments) is None


# Through the client API


@pytest.fixture
def zero_trust(harness: AgentHarness) -> None:
    harness.require_approvals()


GH = "gh issue list"


@pytest.mark.usefixtures("zero_trust")
async def test_the_approval_carries_both_rules_and_always_pattern_writes_the_pattern(
    harness: AgentHarness,
) -> None:
    harness.provider.add(CallTool("bash", {"command": "git log --oneline"}, id="1"), "ok")

    async with harness.client.send_and_stream("go") as reply:
        approval = await next_approval(harness)
        assert approval.subject["always_rule"] == {"tool": "bash", "pattern": "git log --oneline"}
        assert approval.subject["always_pattern_rule"] == {"tool": "bash", "pattern": "git log *"}
        answered = await harness.client.answer_approval(approval.id, "always_pattern")
        result = await reply.result()

    assert (answered.state, answered.answer) == ("approved", "always_pattern")
    assert result.text.endswith("ok")
    assert rules(harness) == [{"tool": "bash", "pattern": "git log *"}]


@pytest.mark.usefixtures("zero_trust")
async def test_the_next_run_with_other_arguments_does_not_ask_but_another_subcommand_does(
    harness: AgentHarness,
) -> None:
    harness.provider.add(CallTool("bash", {"command": "git log --oneline"}, id="1"), "first")
    async with harness.client.send_and_stream("go") as reply:
        approval = await next_approval(harness)
        await harness.client.answer_approval(approval.id, "always_pattern")
        first = await reply.result()

    harness.provider.add(
        CallTool("bash", {"command": "git log --oneline -n 3 --since=2.weeks"}, id="2"),
        CallTool("bash", {"command": "git log --graph --all"}, id="3"),
        CallTool("bash", {"command": "git status --short"}, id="4"),
        "done",
    )
    await harness.client.send_message("again", first.thread_id)
    approval = await next_approval(harness)

    assert approval.call_id == "4"  # the two `git log` calls ran without asking
    assert approval.subject["summary"] == "bash: git status --short"


@pytest.mark.usefixtures("zero_trust")
async def test_the_pattern_never_lets_through_what_the_checker_refuses(
    harness: AgentHarness,
) -> None:
    harness.provider.add(CallTool("bash", {"command": "git log --oneline"}, id="1"), "first")
    async with harness.client.send_and_stream("go") as reply:
        approval = await next_approval(harness)
        await harness.client.answer_approval(approval.id, "always_pattern")
        first = await reply.result()

    harness.provider.add(
        CallTool("bash", {"command": "git log --output=f"}, id="2"),
        CallTool("bash", {"command": "git log | head -3"}, id="3"),
        "done",
    )
    await harness.client.send_message("again", first.thread_id)
    asked = await next_approval(harness)

    assert asked.call_id == "2"
    await harness.client.answer_approval(asked.id, "deny")


@pytest.mark.usefixtures("zero_trust")
async def test_the_exact_always_allow_is_unchanged_and_writes_the_exact_command(
    harness: AgentHarness,
) -> None:
    harness.provider.add(CallTool("bash", {"command": "git log --oneline"}, id="1"), "ok")
    async with harness.client.send_and_stream("go") as reply:
        approval = await next_approval(harness)
        await harness.client.answer_approval(approval.id, "always")
        await reply.result()

    assert rules(harness) == [{"tool": "bash", "pattern": "git log --oneline"}]


@pytest.mark.usefixtures("zero_trust")
async def test_always_pattern_is_refused_where_none_is_offered(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("bash", {"command": "git log | head -3"}, id="1"), "ok")
    await harness.client.send_message("go")
    approval = await next_approval(harness)
    assert approval.subject["always_pattern_rule"] is None

    with pytest.raises(AgentError):
        await harness.client.answer_approval(approval.id, "always_pattern")

    assert rules(harness) == []
    assert await pending_count(harness) == 1  # still waiting for a valid answer
    await harness.client.answer_approval(approval.id, "deny")


@pytest.mark.usefixtures("zero_trust")
async def test_a_protected_write_offers_neither_always_nor_a_pattern(
    harness: AgentHarness,
) -> None:
    (harness.workspace / ".git").mkdir(parents=True)
    harness.provider.add(CallTool("write", {"path": ".git/config", "content": "x"}, id="1"), "no")
    await harness.client.send_message("go")
    approval = await next_approval(harness)

    assert approval.subject["always_rule"] is None
    assert approval.subject["always_pattern_rule"] is None
    for answer in ("always", "always_pattern"):
        with pytest.raises(AgentError):
            await harness.client.answer_approval(approval.id, answer)
    assert rules(harness) == []
    await harness.client.answer_approval(approval.id, "deny")


# Through `pukumahi send`


@pytest.mark.usefixtures("zero_trust")
async def test_send_shows_the_exact_pattern_and_p_writes_it(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("bash", {"command": f"{GH} --limit 100"}, id="1"), "ok")

    result = await harness.cli("send", "list issues", stdin="p\n")

    assert result.code == 0
    assert "[a] always allow" in result.stderr
    assert "[p] always allow `gh issue list *`" in result.stderr
    assert rules(harness) == [{"tool": "bash", "pattern": "gh issue list *"}]


@pytest.mark.usefixtures("zero_trust")
async def test_send_a_still_writes_the_exact_command(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("bash", {"command": f"{GH} --limit 100"}, id="1"), "ok")

    result = await harness.cli("send", "list issues", stdin="a\n")

    assert result.code == 0
    assert rules(harness) == [{"tool": "bash", "pattern": "gh issue list --limit 100"}]


@pytest.mark.usefixtures("zero_trust")
async def test_send_does_not_offer_a_pattern_for_a_piped_command(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("bash", {"command": f"{GH} 2>&1 | head -60"}, id="1"), "ok")

    result = await harness.cli("send", "list issues", stdin="p\ny\n")

    assert result.code == 0
    assert "[p]" not in result.stderr
    assert "no pattern can be offered" in result.stderr
    assert rules(harness) == []


# Through the full-screen CLI


@pytest.mark.usefixtures("zero_trust")
async def test_the_full_screen_cli_shows_the_pattern_and_p_writes_it(
    harness: AgentHarness,
) -> None:
    harness.provider.add(CallTool("bash", {"command": "git log --oneline"}, id="1"), "logged")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 0)
        await pilot.press("n")
        await pilot.press(*"go", "enter")
        await eventually(lambda: len(approval_prompts(app)) == 1)
        [prompt] = approval_prompts(app)
        assert "[a] always allow" in prompt
        assert "[p] always allow `git log *`" in prompt

        await pilot.press("p")
        await eventually(lambda: reply_texts(app) == ["logged"])
    assert rules(harness) == [{"tool": "bash", "pattern": "git log *"}]


@pytest.mark.usefixtures("zero_trust")
async def test_the_full_screen_cli_offers_no_pattern_for_a_piped_command(
    harness: AgentHarness,
) -> None:
    harness.provider.add(CallTool("bash", {"command": "git log | head"}, id="1"), "x")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 0)
        await pilot.press("n")
        await pilot.press(*"go", "enter")
        await eventually(lambda: len(approval_prompts(app)) == 1)
        [prompt] = approval_prompts(app)
        assert "[a] always allow" in prompt
        assert "[p]" not in prompt
        await pilot.press("n")


# The system prompt


async def test_the_system_prompt_tells_the_model_to_use_plain_pipe_free_commands(
    harness: AgentHarness,
) -> None:
    harness.provider.add("hello")
    await harness.client.send("hi")

    [(_, context)] = harness.provider.calls
    section = context.system_prompt.partition("# Running commands")[2]
    assert section, "the prompt has a Running commands section"
    assert "pipe" in section
    assert "Permission" in section
