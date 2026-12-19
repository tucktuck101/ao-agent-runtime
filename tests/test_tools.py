"""Ticket #5: the Agent acts in the workspace with the `read`, `write` and `bash` Tools."""

import asyncio
import errno
import os
import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from pukumahi.config import Settings
from pukumahi.data.storage import WorkItem
from pukumahi.harness.loop import ModelChoice, run_agent_loop
from pukumahi.harness.messages import (
    AssistantMessage,
    Message,
    TextBlock,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)
from pukumahi.harness.provider import TextDelta, ToolSpec
from pukumahi.harness.providers.fake import CallTool, Reply, ScriptedProvider
from pukumahi.harness.tool_user import ToolUser
from pukumahi.harness.tools import (
    Allow,
    Block,
    Decision,
    Tool,
    ToolError,
    ToolOutput,
    ToolRegistry,
)
from pukumahi.runner import tools as runner_tools
from pukumahi.runner.tools import confine, read_confined, write_confined
from tests.support import AgentHarness, eventually


def files_in(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.is_file())


def same_path(a: str | Path, b: Path) -> bool:
    return Path(a).resolve() == b.resolve()


async def tool_results(harness: AgentHarness, thread_id: str) -> list[ToolResultMessage]:
    view = await harness.client.get_thread(thread_id)
    return [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]


async def test_agent_writes_a_script_runs_it_and_reports_the_output(
    harness: AgentHarness,
) -> None:
    harness.provider.add(
        CallTool("write", {"path": "hello.sh", "content": "echo hello from the script\n"}),
        CallTool("bash", {"command": "sh hello.sh"}),
        "The script printed: hello from the script",
    )

    result = await harness.client.send("write a script and run it")

    assert result.error is None
    assert (harness.workspace / "hello.sh").read_text() == "echo hello from the script\n"
    assert "The script printed: hello from the script" in result.text
    [bash_result] = (await tool_results(harness, result.thread_id))[1:]
    assert bash_result.tool_name == "bash"
    assert bash_result.text == "hello from the script\n"
    assert not bash_result.is_error


async def test_every_model_call_and_tool_step_is_stored_in_order(harness: AgentHarness) -> None:
    harness.provider.add(
        CallTool("write", {"path": "a.txt", "content": "A"}, id="w1", text="Writing it."),
        CallTool("read", {"path": "a.txt"}, id="r1"),
        "Done.",
    )

    result = await harness.client.send("go")
    thread = await harness.client.get_thread(result.thread_id)

    messages = [m.message for m in thread.messages]
    assert [type(m) for m in messages] == [
        UserMessage,
        AssistantMessage,
        ToolResultMessage,
        AssistantMessage,
        ToolResultMessage,
        AssistantMessage,
    ]
    write_turn, write_result, read_turn, read_result, last = messages[1:]
    assert isinstance(write_turn, AssistantMessage)
    assert write_turn.text == "Writing it."
    assert write_turn.tool_calls == (ToolCall("w1", "write", {"path": "a.txt", "content": "A"}),)
    assert isinstance(write_result, ToolResultMessage)
    assert write_result.tool_call_id == "w1"
    assert isinstance(read_result, ToolResultMessage)
    assert (read_result.tool_call_id, read_result.text) == ("r1", "A")
    assert isinstance(last, AssistantMessage)
    assert last.text == "Done."
    assert isinstance(read_turn, AssistantMessage)


async def test_each_step_is_stored_before_the_next_model_call(harness: AgentHarness) -> None:
    gate = asyncio.Event()
    harness.provider.add(
        CallTool("write", {"path": "a.txt", "content": "A"}), Reply("finished", gate=gate)
    )

    sent = await harness.client.send_message("go")
    await eventually(lambda: len(harness.provider.calls) == 2)  # now waiting on the gate
    thread = await harness.client.get_thread(sent.thread_id)

    kinds = [type(m.message) for m in thread.messages]
    assert kinds == [UserMessage, AssistantMessage, ToolResultMessage]
    gate.set()


async def test_model_sees_tool_results_and_the_tool_definitions(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("bash", {"command": "echo hi"}, id="b1"), "ok")

    await harness.client.send("run it")

    (_, first), (_, second) = harness.provider.calls
    names = {t.name for t in first.tools}
    assert {"read", "write", "bash", "remember", "forget", "read_memory"} <= names
    assert {"create_schedule", "create_timer", "list_tasks", "cancel_task"} <= names
    assert {"list_threads", "archive_thread", "delete_thread"} <= names
    assert all(t.parameters["type"] == "object" for t in first.tools)
    assert second.messages[-1] == ToolResultMessage("b1", "bash", "hi\n")


async def test_tool_calls_and_results_stream_as_events_in_order(harness: AgentHarness) -> None:
    harness.provider.add(
        CallTool("bash", {"command": "echo hi"}, id="b1", text="Running."), "All done"
    )

    async with harness.client.send_and_stream("go") as reply:
        events = [e async for e in reply]

    assert [e.type for e in events if e.type != "reply.delta"] == [
        "reply.started",
        "tool.started",
        "tool.finished",
        "reply.done",
    ]
    started = next(e for e in events if e.type == "tool.started")
    finished = next(e for e in events if e.type == "tool.finished")
    assert started.data["call_id"] == finished.data["call_id"] == "b1"
    assert started.data["name"] == "bash"
    assert started.data["arguments"] == {"command": "echo hi"}
    assert (finished.data["text"], finished.data["is_error"]) == ("hi\n", False)


async def test_send_shows_tool_calls_and_results_inline(harness: AgentHarness) -> None:
    harness.provider.add(
        CallTool("write", {"path": "n.txt", "content": "1\n2\n"}, text="I will write it."),
        CallTool("bash", {"command": "cat n.txt"}),
        "It contains two lines.",
    )

    result = await harness.cli("send", "do it")

    assert result.code == 0
    assert result.stdout.splitlines() == [
        "I will write it.",
        "[tool] write n.txt",
        "  Wrote 4 bytes to n.txt",
        "[tool] bash: cat n.txt",
        "  1",
        "  2",
        "It contains two lines.",
    ]


async def test_inline_results_are_cut_to_a_few_lines(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("bash", {"command": "seq 1 100"}), "done")

    result = await harness.cli("send", "count")

    lines = result.stdout.splitlines()
    assert lines[:2] == ["[tool] bash: seq 1 100", "  1"]
    assert "  ... (92 more lines)" in lines
    assert "  100" not in lines


# read and write are confined to the workspace


async def test_read_and_write_work_on_files_in_subdirectories_of_the_workspace(
    harness: AgentHarness,
) -> None:
    harness.provider.add(
        CallTool("write", {"path": "notes/deep/a.txt", "content": "hello"}),
        CallTool("read", {"path": str(harness.workspace / "notes/deep/a.txt")}),
        "ok",
    )

    result = await harness.client.send("go")

    assert (harness.workspace / "notes/deep/a.txt").read_text() == "hello"
    assert [(r.text, r.is_error) for r in await tool_results(harness, result.thread_id)][1] == (
        "hello",
        False,
    )


async def test_read_outside_the_workspace_is_refused(harness: AgentHarness, tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("top secret")
    (harness.workspace / "link").symlink_to(tmp_path)
    harness.provider.add(
        CallTool("read", {"path": "../secret.txt"}, id="1"),
        CallTool("read", {"path": str(tmp_path / "secret.txt")}, id="2"),
        CallTool("read", {"path": "link/secret.txt"}, id="3"),
        "ok",
    )

    result = await harness.client.send("go")

    results = await tool_results(harness, result.thread_id)
    assert len(results) == 3
    for r in results:
        assert r.is_error
        assert "outside the workspace" in r.text
        assert "top secret" not in r.text


async def test_write_outside_the_workspace_is_refused(
    harness: AgentHarness, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    files_before = files_in(tmp_path)
    (harness.workspace / "link").symlink_to(outside)
    harness.provider.add(
        CallTool("write", {"path": "../escape.txt", "content": "x"}, id="1"),
        CallTool("write", {"path": str(outside / "abs.txt"), "content": "x"}, id="2"),
        CallTool("write", {"path": "link/via-link.txt", "content": "x"}, id="3"),
        "ok",
    )

    result = await harness.client.send("go")

    assert all(r.is_error for r in await tool_results(harness, result.thread_id))
    assert files_in(tmp_path) == files_before
    assert files_in(outside) == []


async def test_large_files_are_cut_when_read(harness: AgentHarness) -> None:
    harness.workspace.mkdir(exist_ok=True)
    (harness.workspace / "big.txt").write_text("x" * 200_000)
    harness.provider.add(CallTool("read", {"path": "big.txt"}), "ok")

    result = await harness.client.send("go")

    [read] = await tool_results(harness, result.thread_id)
    assert len(read.text) < 60_000
    assert "truncated" in read.text


# bash


async def test_bash_runs_in_the_workspace_and_failures_are_errors(harness: AgentHarness) -> None:
    harness.provider.add(
        CallTool("bash", {"command": "pwd"}, id="1"),
        CallTool("bash", {"command": "echo oops >&2; exit 3"}, id="2"),
        "ok",
    )

    result = await harness.client.send("go")

    pwd, failed = await tool_results(harness, result.thread_id)
    assert same_path(pwd.text.strip(), harness.workspace)
    assert failed.is_error
    assert "oops" in failed.text
    assert "exit code 3" in failed.text


async def test_bash_does_not_expose_the_provider_key(
    harness: AgentHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-secret")
    harness.provider.add(CallTool("bash", {"command": "env"}), "ok")

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert "sk-secret" not in out.text


async def test_bash_turns_off_the_git_settings_that_run_programs(
    harness: AgentHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A repository's own config can name programs git runs on `status` and `commit`
    # (the setting a cloned repository, or a command that edited `.git/config`, leaves behind).
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    repo, log = harness.workspace, harness.workspace / "ran.log"
    script = repo / "ran.sh"
    script.write_text(f'#!/bin/sh\necho "$0" >> {log}\n')
    hooks = repo / "hooks"
    hooks.mkdir()
    (hooks / "pre-commit").write_text(f"#!/bin/sh\necho pre-commit >> {log}\n")
    for program in (script, hooks / "pre-commit"):
        program.chmod(0o755)

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "t")
    git("config", "user.email", "t@example.com")
    (repo / "a.txt").write_text("one\n")
    git("add", "a.txt")
    git("commit", "-qm", "one")
    git("config", "core.fsmonitor", f"{script} fsmonitor")
    git("config", "core.hooksPath", str(hooks))
    (repo / "a.txt").write_text("two\n")
    git("status")
    assert log.exists()  # without the Tool environment, they run
    log.unlink()
    harness.provider.add(
        CallTool("bash", {"command": "git status --short --untracked-files=no"}, id="1"),
        CallTool("bash", {"command": "git commit -qam two"}, id="2"),
        CallTool("bash", {"command": "git config core.pager"}, id="3"),
        "done",
    )

    result = await harness.client.send("go")

    status, commit, pager = await tool_results(harness, result.thread_id)
    assert status.text == " M a.txt\n"
    assert not commit.is_error, commit.text
    assert pager.text == "cat\n"
    assert not log.exists(), log.read_text()


async def test_bash_keeps_the_git_settings_the_operator_gave_the_agent(
    harness: AgentHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "alias.hello")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "!echo hello")
    harness.provider.add(
        CallTool("bash", {"command": "git hello && git config core.hooksPath"}, id="1"), "done"
    )

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert out.text == "hello\n/dev/null\n"


def _repo_with_a_program(repo: Path, log: Path) -> Callable[..., None]:
    """A repository in `repo` with one commit of `a.txt` and `b.txt` (both changed afterwards),
    and `program`, an executable that logs that it ran. Returns a runner for git commands in it."""
    program = repo / "program.sh"
    program.write_text(f'#!/bin/sh\necho "$0 $*" >> {log}\ncat\n')
    program.chmod(0o755)

    def git(*args: str, check: bool = True) -> None:
        subprocess.run(["git", *args], cwd=repo, check=check, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "t")
    git("config", "user.email", "t@example.com")
    for name in ("a.txt", "b.txt"):
        (repo / name).write_text("one\n")
    (repo / ".gitattributes").write_text("a.txt filter=x\nb.txt filter=Case.Dots\n")
    git("add", "a.txt", "b.txt", ".gitattributes")
    git("commit", "-qm", "one")
    for name in ("a.txt", "b.txt"):
        (repo / name).write_text("two\n")
    return git


async def test_bash_turns_off_the_content_filters_a_repository_defines(
    harness: AgentHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `.git/config` names a program (`filter.<name>.clean`, `.process`) that `git status` and
    # `git diff` run for every changed file the `.gitattributes` gives that filter.
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    repo, log = harness.workspace, harness.workspace / "ran.log"
    git = _repo_with_a_program(repo, log)
    git("config", "filter.x.clean", f"{repo}/program.sh clean")
    git("config", "filter.Case.Dots.process", f"{repo}/program.sh process")
    git("config", "filter.Case.Dots.required", "true")
    git("status", check=False)  # fails: a required filter
    assert log.exists()  # without the Tool environment, they run
    log.unlink()
    harness.provider.add(
        CallTool("bash", {"command": "git status --short --untracked-files=no"}, id="1"),
        CallTool("bash", {"command": "git diff --stat"}, id="2"),
        CallTool("bash", {"command": "git config filter.x.clean"}, id="3"),
        "done",
    )

    result = await harness.client.send("go")

    status, diff, config = await tool_results(harness, result.thread_id)
    assert status.text == " M a.txt\n M b.txt\n"
    assert " a.txt | 2 +-" in diff.text
    assert config.text == "\n"  # the Tool environment blanks the clean command
    assert not log.exists(), log.read_text()


async def test_bash_turns_off_the_program_git_runs_for_a_signature_format(
    harness: AgentHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `git log --format=%GS` runs `gpg.program` from the repository's config, whatever
    # `log.showSignature` says, for a commit that carries a signature.
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    repo, log = harness.workspace, harness.workspace / "ran.log"
    git = _repo_with_a_program(repo, log)

    def commit_signed() -> None:
        raw = subprocess.run(
            ["git", "cat-file", "commit", "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        head, _, message = raw.partition("\n\n")
        signature = "gpgsig -----BEGIN PGP SIGNATURE-----\n \n abc\n -----END PGP SIGNATURE-----"
        signed = subprocess.run(
            ["git", "hash-object", "-t", "commit", "-w", "--stdin"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
            input=f"{head}\n{signature}\n\n{message}",
        ).stdout.strip()
        git("update-ref", "HEAD", signed)

    commit_signed()
    for key in ("gpg.program", "gpg.ssh.program", "gpg.x509.program"):
        git("config", key, f"{repo}/program.sh")
    git("log", "-1", "--format=%GS")
    assert log.exists()  # without the Tool environment, it runs
    log.unlink()
    harness.provider.add(
        CallTool("bash", {"command": "git log -1 --format=%GS"}, id="1"),
        CallTool("bash", {"command": "git log -1 --show-signature"}, id="2"),
        "done",
    )

    result = await harness.client.send("go")

    await tool_results(harness, result.thread_id)
    assert not log.exists(), log.read_text()


class _Programs:
    """What the tests of git sinks share: a program that logs the name it is given to `log` (the
    one a config names, to see whether git ran it), and git commands for building repositories."""

    def __init__(self, log: Path, program: Path) -> None:
        self.log, self.program = log, program
        program.write_text(f'#!/bin/sh\necho "$1" >> {log}\ncat\n')
        program.chmod(0o755)

    def git(self, cwd: Path, *args: str) -> str:
        done = subprocess.run(
            ["git", "-c", "protocol.file.allow=always", *args],
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
        )
        return done.stdout

    def identify(self, repo: Path) -> None:
        self.git(repo, "config", "user.name", "t")
        self.git(repo, "config", "user.email", "t@example.com")

    def ran(self) -> set[str]:
        return set(self.log.read_text().split()) if self.log.exists() else set()

    def forget_runs(self) -> None:
        self.log.unlink()


class _Submodules(_Programs):
    """A repository in `repo` with one submodule `sub`, a submodule `sub/deep` inside it, and an
    embedded repository `emb` (a gitlink with no `.gitmodules` entry). Each of the three
    repositories has its own config naming programs, which log their repository's name to `log`."""

    def __init__(self, repo: Path, log: Path, support: Path) -> None:
        support.mkdir()
        super().__init__(log, support / "program.sh")
        self.repo, self.support = repo, support
        for name in ("deep", "sub"):
            origin = self.support / name
            origin.mkdir()
            self.git(origin, "init", "-q")
            self.identify(origin)
            (origin / "a.txt").write_text("one\n")
            (origin / "b.txt").write_text("one\n")
            (origin / ".gitattributes").write_text("a.txt filter=f\nb.txt diff=d\n")
            self.git(origin, "add", ".")
            self.git(origin, "commit", "-qm", name)
        self.git(repo, "init", "-q")
        self.identify(repo)
        self.git(self.support / "sub", "submodule", "add", "-q", str(self.support / "deep"), "deep")
        self.git(self.support / "sub", "commit", "-qm", "deep")
        self.git(repo, "submodule", "add", "-q", str(self.support / "sub"), "sub")
        self.git(repo, "submodule", "update", "--init", "--recursive", "-q")
        emb = repo / "emb"
        emb.mkdir()
        self.git(emb, "init", "-q")
        self.identify(emb)
        (emb / "a.txt").write_text("one\n")
        (emb / "b.txt").write_text("one\n")
        (emb / ".gitattributes").write_text("a.txt filter=f\nb.txt diff=d\n")
        self.git(emb, "add", ".")
        self.git(emb, "commit", "-qm", "emb")
        self.git(repo, "add", "emb", "sub")
        self.git(repo, "commit", "-qm", "all")

    @property
    def repositories(self) -> dict[str, Path]:
        return {
            "sub": self.repo / "sub",
            "deep": self.repo / "sub" / "deep",
            "emb": self.repo / "emb",
        }

    def name_programs(self, *settings: str) -> None:
        """Set each of `settings` (the keys of programs, or of filters and diff drivers) in each
        of the three repositories, to the program that logs the repository's name."""
        for name, path in self.repositories.items():
            for setting in settings:
                self.git(path, "config", setting, f"{self.program} {name}")

    def change_files(self) -> None:
        """Change `a.txt` and `b.txt` in every repository without changing their size."""
        for path in self.repositories.values():
            (path / "a.txt").write_text("two\n")
            (path / "b.txt").write_text("two\n")


@pytest.fixture
def submodules(harness: AgentHarness, monkeypatch: pytest.MonkeyPatch) -> _Submodules:
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    return _Submodules(
        harness.workspace, harness.workspace / "ran.log", harness.workspace.parent / "support"
    )


async def test_bash_turns_off_the_content_filters_a_submodule_defines(
    harness: AgentHarness, submodules: _Submodules
) -> None:
    # `git status` and `git diff` ask each submodule whether it changed, in a child process that
    # reads the submodule's own config and hashes its files through the filters named there; the
    # superproject's config does not name them. Nor does a nested submodule's, or an embedded
    # repository's.
    submodules.name_programs("filter.f.clean", "filter.f.smudge")
    submodules.git(submodules.repo, "config", "status.submoduleSummary", "true")
    submodules.change_files()
    submodules.git(submodules.repo, "status")
    assert submodules.ran() == {"sub", "deep", "emb"}  # without the Tool environment, they run
    submodules.log.unlink()
    harness.provider.add(
        CallTool("bash", {"command": "git status --short --untracked-files=no"}, id="1"),
        CallTool("bash", {"command": "git status"}, id="2"),
        CallTool("bash", {"command": "git diff --stat"}, id="3"),
        CallTool("bash", {"command": "git -C sub config filter.f.clean"}, id="4"),
        "done",
    )

    result = await harness.client.send("go")

    status, long_status, diff, config = await tool_results(harness, result.thread_id)
    assert status.text == " m emb\n m sub\n"
    assert not long_status.is_error, long_status.text
    assert " emb | 0" in diff.text and " sub | 0" in diff.text
    assert config.text == "\n"
    assert submodules.ran() == set()


async def test_bash_turns_off_the_content_filters_of_submodules_outside_the_workspace_folder(
    harness: AgentHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The workspace can be a folder inside a repository: `git status` there still looks inside
    # every submodule of the repository, also those outside the folder.
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    repo = harness.workspace.parent
    log = repo / "ran.log"
    submodules = _Submodules(repo, log, repo / "support")
    submodules.name_programs("filter.f.clean")
    submodules.change_files()
    harness.workspace.mkdir(exist_ok=True)
    submodules.git(harness.workspace, "status")
    assert submodules.ran() == {"sub", "deep", "emb"}  # without the Tool environment, they run
    log.unlink()
    harness.provider.add(CallTool("bash", {"command": "git status --short"}, id="1"), "done")

    result = await harness.client.send("go")

    [status] = await tool_results(harness, result.thread_id)
    assert not status.is_error, status.text
    assert submodules.ran() == set()


async def test_bash_turns_off_diff_programs_a_submodule_defines_for_a_patch_of_a_submodule(
    harness: AgentHarness, submodules: _Submodules
) -> None:
    # With `diff.submodule=diff` in the repository's config, `git diff` and `git show` show what
    # changed inside a submodule by running `git diff` there, and that child does not take
    # `--no-ext-diff --no-textconv` from its parent: the submodule's drivers run.
    submodules.git(submodules.repo, "config", "diff.submodule", "diff")
    submodules.name_programs("diff.d.textconv", "diff.d.command", "diff.external")
    submodules.name_programs("filter.f.clean")
    submodules.change_files()
    submodules.git(submodules.repo, "diff", "--no-ext-diff", "--no-textconv")
    assert submodules.ran() >= {"sub", "emb"}  # without the Tool environment, they run
    submodules.log.unlink()
    harness.provider.add(
        CallTool("bash", {"command": "git diff --no-ext-diff --no-textconv"}, id="1"),
        CallTool("bash", {"command": "git show --no-ext-diff --no-textconv"}, id="2"),
        CallTool("bash", {"command": "git config diff.submodule"}, id="3"),
        "done",
    )

    result = await harness.client.send("go")

    diff, show, setting = await tool_results(harness, result.thread_id)
    assert not diff.is_error and not show.is_error
    assert "Subproject commit" in diff.text
    assert setting.text == "short\n"
    assert submodules.ran() == set()


async def test_bash_turns_off_the_settings_that_run_programs_in_a_submodules_processes(
    harness: AgentHarness, submodules: _Submodules
) -> None:
    # The environment settings (`core.fsmonitor`, `core.hooksPath`) must reach git's child
    # processes: `git status` runs `git status` in each submodule, and `git submodule update`
    # checks out in each, which runs that submodule's `post-checkout` hook.
    submodules.name_programs("core.fsmonitor")
    for name in ("sub", "deep"):
        git_dir = Path(
            submodules.git(submodules.repositories[name], "rev-parse", "--absolute-git-dir").strip()
        )
        hook = git_dir / "hooks" / "post-checkout"
        hook.write_text(f"#!/bin/sh\necho hook-{name} >> {submodules.log}\n")
        hook.chmod(0o755)
    sub = submodules.repositories["sub"]
    (sub / "c.txt").write_text("c\n")
    submodules.git(sub, "add", "c.txt")
    submodules.git(sub, "commit", "-qm", "c")
    submodules.git(submodules.repo, "commit", "-qam", "sub moves on")
    submodules.git(sub, "checkout", "-q", "HEAD~1")
    submodules.git(submodules.repo, "status")
    assert {"sub", "deep", "emb"} <= submodules.ran()  # without the Tool environment, they run
    submodules.log.unlink()
    harness.provider.add(
        CallTool("bash", {"command": "git status --short --untracked-files=no"}, id="1"),
        CallTool("bash", {"command": "git submodule update --recursive"}, id="2"),
        "done",
    )

    result = await harness.client.send("go")

    _, update = await tool_results(harness, result.thread_id)
    assert not update.is_error, update.text
    assert (sub / "c.txt").exists()  # the update ran
    assert submodules.ran() == set()


def _git(cwd: Path, *args: str | bytes, check: bool = True) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True)


def _locale_where_git_skips_a_name_that_is_not_utf8(repo: Path) -> str:
    """A UTF-8 locale in which `.` in git's regular expressions does not match the byte 0xff,
    found by asking git of `repo`, whose config has a filter named with it. Skips if none."""
    for locale in ("C.UTF-8", "en_US.UTF-8"):
        listed = subprocess.run(
            ["git", "config", "--name-only", "--get-regexp", r"^filter\..+\.clean$"],
            cwd=repo,
            capture_output=True,
            env={**os.environ, "LC_ALL": locale},
        ).stdout
        if not listed:
            return locale
    pytest.skip("no UTF-8 locale here hides a filter named with a byte that is not UTF-8")


async def test_bash_turns_off_a_content_filter_whose_name_is_not_utf8(
    harness: AgentHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Under a UTF-8 locale git's `.` skips a byte that is not valid UTF-8, so a query for
    # `filter\..+\.clean` does not list such a name; and the name must reach git's environment
    # as the same bytes, or it names another filter.
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    repo, log = harness.workspace, harness.workspace / "ran.log"
    _repo_with_a_program(repo, log)
    (repo / ".gitattributes").write_bytes(b"a.txt filter=\xff\n")
    _git(repo, "config", b"filter.\xff.clean", f"{repo}/program.sh clean")
    monkeypatch.setenv("LC_ALL", _locale_where_git_skips_a_name_that_is_not_utf8(repo))
    _git(repo, "status")
    assert log.exists()  # without the Tool environment, it runs
    log.unlink()
    harness.provider.add(
        CallTool("bash", {"command": "git status --short --untracked-files=no"}, id="1"), "done"
    )

    result = await harness.client.send("go")

    [status] = await tool_results(harness, result.thread_id)
    assert not status.is_error and " M a.txt" in status.text, status.text
    assert not log.exists(), log.read_text()


@pytest.fixture
def stuck_pipe(harness: AgentHarness) -> Iterator[Path]:
    """The workspace is a repository whose config includes a named pipe nobody writes to, so a
    git that reads the config waits for ever. Yields the pipe."""
    repo = harness.workspace
    _git(repo, "init", "-q")
    pipe = repo / "stuck"
    os.mkfifo(pipe)
    with (repo / ".git" / "config").open("a") as config:
        config.write(f"[include]\n\tpath = {pipe}\n")
    yield pipe
    while not _nothing_reads(pipe):  # a git left waiting by a failing test: let it go
        os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))


def _nothing_reads(pipe: Path) -> bool:
    """Whether no process has `pipe` open for reading (a non-blocking open for writing then
    fails with ENXIO)."""
    try:
        os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
    except OSError as exc:
        if exc.errno == errno.ENXIO:
            return True
        raise
    return False


async def test_git_is_refused_when_it_does_not_answer_which_repositories_there_are(
    harness: AgentHarness, stuck_pipe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner_tools, "GIT_QUERY_SECONDS", 0.5)
    harness.provider.add(
        CallTool("bash", {"command": "echo hi > ran.txt"}, id="1"),
        CallTool("bash", {"command": "git status"}, id="2"),
        "done",
    )

    result = await harness.client.send("go")

    plain, status = await tool_results(harness, result.thread_id)
    assert not plain.is_error, plain.text  # a command that starts no git is not held up
    assert (harness.workspace / "ran.txt").exists()
    assert status.is_error and "git did not answer" in status.text, status.text
    assert str(harness.workspace.resolve()) in status.text  # where it waited
    assert _nothing_reads(stuck_pipe)  # the git that waited was killed


async def test_stopping_the_agent_kills_the_git_processes_asking_about_repositories(
    harness: AgentHarness, stuck_pipe: Path
) -> None:
    def asking_git() -> bool:
        ps = subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True).stdout
        return any("--get-regexp" in line and "filter" in line for line in ps.splitlines())

    harness.provider.add(CallTool("bash", {"command": "git status"}))
    await harness.client.send_message("go")
    await eventually(asking_git)

    await harness.stop()

    await eventually(lambda: _nothing_reads(stuck_pipe))


def _embedded_repository(repo: Path, name: str) -> None:
    folder = repo / name
    folder.mkdir()
    commit = ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q"]
    for args in (["init", "-q"], [*commit, "--allow-empty", "-m", name]):
        subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True)


async def test_git_is_refused_when_the_repository_reaches_more_repositories_than_it_asks_about(
    harness: AgentHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner_tools, "MAX_REPOSITORIES", 3)
    repo = harness.workspace
    _git(repo, "init", "-q")
    for name in ("one", "two"):
        _embedded_repository(repo, name)
    _git(repo, "add", "-A")
    harness.provider.add(CallTool("bash", {"command": "git status --short"}), "done")

    result = await harness.client.send("go")

    [within] = await tool_results(harness, result.thread_id)
    assert not within.is_error, within.text  # three repositories: the limit

    _embedded_repository(repo, "three")
    _git(repo, "add", "-A")
    harness.provider.add(
        CallTool("bash", {"command": "echo hi > beyond.txt"}, id="1"),
        CallTool("bash", {"command": "git status --short"}, id="2"),
        "done",
    )

    result = await harness.client.send("go")

    plain, beyond = await tool_results(harness, result.thread_id)
    assert not plain.is_error and (repo / "beyond.txt").exists()
    assert beyond.is_error and "more than 3 git repositories" in beyond.text, beyond.text


async def test_git_is_refused_when_it_cannot_read_a_repository_it_would_look_inside(
    harness: AgentHarness, submodules: _Submodules
) -> None:
    # `git status` runs in a submodule without the ownership check, so a failing query is not
    # one that git's own child would also fail: nothing could be blanked, and git does not run.
    sub = submodules.repositories["sub"]
    git_dir = Path(submodules.git(sub, "rev-parse", "--absolute-git-dir").strip())
    with (git_dir / "config").open("a") as config:
        config.write("[filter\n")
    harness.provider.add(
        CallTool("bash", {"command": "echo hi > ran.txt"}, id="1"),
        CallTool("bash", {"command": "git status"}, id="2"),
        "done",
    )

    result = await harness.client.send("go")

    plain, status = await tool_results(harness, result.thread_id)
    assert not plain.is_error and (harness.workspace / "ran.txt").exists()
    assert status.is_error and str(sub.resolve()) in status.text, status.text


async def test_git_is_refused_when_it_cannot_read_the_repository_of_the_workspace(
    harness: AgentHarness,
) -> None:
    repo = harness.workspace
    _git(repo, "init", "-q")
    with (repo / ".git" / "config").open("a") as config:
        config.write("[filter\n")
    harness.provider.add(
        CallTool("bash", {"command": "echo hi > ran.txt"}, id="1"),
        CallTool("bash", {"command": "git status"}, id="2"),
        "done",
    )

    result = await harness.client.send("go")

    plain, status = await tool_results(harness, result.thread_id)
    assert not plain.is_error and (repo / "ran.txt").exists()
    assert status.is_error and "bad config line" in status.text, status.text


async def test_bash_runs_where_git_is_not_installed(
    harness: AgentHarness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "bash").symlink_to(shutil.which("bash") or "/bin/bash")
    monkeypatch.setenv("PATH", str(bin_dir))
    harness.provider.add(CallTool("bash", {"command": "echo hi"}), "done")

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert out.text == "hi\n" and not out.is_error


async def test_bash_turns_off_the_filters_of_a_repository_that_belongs_to_another_user(
    harness: AgentHarness, submodules: _Submodules, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `git status` runs in a gitlink with `GIT_DIR=.git`, so it reads one that another user owns,
    # where a plain `git config` there finds no repository and lists nothing. Here git is told
    # that every folder belongs to another user, except those named in `safe.directory`.
    emb = submodules.repositories["emb"]
    submodules.git(emb, "config", "filter.f.clean", f"{submodules.program} emb")
    (emb / "a.txt").write_text("two\n")
    safe = [
        path.resolve()
        for path in (submodules.repo, *submodules.repositories.values())
        if path != emb
    ]
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    monkeypatch.setenv("GIT_CONFIG_COUNT", str(len(safe)))
    for number, path in enumerate(safe):
        monkeypatch.setenv(f"GIT_CONFIG_KEY_{number}", "safe.directory")
        monkeypatch.setenv(f"GIT_CONFIG_VALUE_{number}", str(path))
    _git(submodules.repo, "status", check=False)
    if "emb" not in submodules.ran():
        pytest.skip("this git does not look inside a gitlink that belongs to another user")
    submodules.log.unlink()
    harness.provider.add(CallTool("bash", {"command": "git status --short"}, id="1"), "done")

    result = await harness.client.send("go")

    [status] = await tool_results(harness, result.thread_id)
    assert not status.is_error, status.text
    assert submodules.ran() == set()


async def test_bash_turns_off_the_filters_of_a_repository_a_gitlink_was_linked_to(
    harness: AgentHarness, submodules: _Submodules
) -> None:
    # A folder that held a gitlink and is now a link to a repository outside this one: git 2.39
    # still runs `git status` in it, and that reads the other repository's config, the only one
    # that names this filter.
    emb = submodules.repositories["emb"]
    submodules.git(emb, "config", "filter.f.clean", f"{submodules.program} emb")
    (emb / "a.txt").write_text("two\n")
    outside = submodules.support / "outside"
    shutil.move(emb, outside)
    (submodules.repo / "emb").symlink_to(outside)
    _git(submodules.repo, "status", check=False)  # git 2.47 stops: "not to be a symbolic link"
    if "emb" not in submodules.ran():
        pytest.skip("this git does not look inside a link that replaced a gitlink")
    submodules.log.unlink()
    harness.provider.add(CallTool("bash", {"command": "git status --short"}, id="1"), "done")

    result = await harness.client.send("go")

    [status] = await tool_results(harness, result.thread_id)
    assert not status.is_error, status.text
    assert submodules.ran() == set()


async def test_git_runs_when_a_gitlink_was_replaced_by_a_link_back_to_the_repository(
    harness: AgentHarness, submodules: _Submodules
) -> None:
    # (`git status` there is no test: git itself looks inside the link again and again.)
    emb = submodules.repo / "emb"
    shutil.rmtree(emb)
    emb.symlink_to(submodules.repo)
    harness.provider.add(CallTool("bash", {"command": "git rev-parse --show-toplevel"}), "done")

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert not out.is_error and same_path(out.text.strip(), submodules.repo), out.text


class _Clones(_Programs):
    """Repositories in folders of the workspace (which is not itself a repository), each with its
    own config naming a content filter whose program logs the repository's name."""

    def __init__(self, workspace: Path) -> None:
        super().__init__(workspace.parent / "ran.log", workspace.parent / "program.sh")
        self.workspace = workspace

    def clone(self, folder: str) -> Path:
        """A repository in `folder` (relative to the workspace) with `a.txt` changed since its
        commit, which a filter named like the folder handles: the program of its config."""
        repo = self.workspace / folder
        repo.mkdir(parents=True)
        self.git(repo, "init", "-q")
        self.identify(repo)
        (repo / "a.txt").write_text("one\n")
        (repo / ".gitattributes").write_text(f"a.txt filter={repo.name}\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-qm", "one")
        self.git(repo, "config", f"filter.{repo.name}.clean", f"{self.program} {repo.name}")
        (repo / "a.txt").write_text("two\n")
        return repo


@pytest.fixture
def clones(harness: AgentHarness, monkeypatch: pytest.MonkeyPatch) -> _Clones:
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    return _Clones(harness.workspace)


async def test_bash_turns_off_the_content_filters_of_a_repository_in_a_subfolder(
    harness: AgentHarness, clones: _Clones
) -> None:
    # `cd x && git status` reads `x`'s own config, and nothing in the workspace (not a repository
    # here) names the filter that config does.
    clones.clone("x")
    clones.git(harness.workspace / "x", "status")
    assert clones.ran() == {"x"}  # without the Tool environment, it runs
    clones.forget_runs()
    harness.provider.add(
        CallTool("bash", {"command": "cd x && git status --short"}, id="1"),
        CallTool("bash", {"command": "cd x && git diff --stat"}, id="2"),
        "done",
    )

    result = await harness.client.send("go")

    status, diff = await tool_results(harness, result.thread_id)
    assert status.text == " M a.txt\n"
    assert " a.txt | 2 +-" in diff.text
    assert clones.ran() == set()


async def test_bash_turns_off_the_filters_of_repositories_wherever_they_are_below_the_workspace(
    harness: AgentHarness, clones: _Clones
) -> None:
    # Deep down, in a folder that starts with a dot, inside another repository's folder, and,
    # where the workspace is a repository too, in a clone that was never added to it (so `git
    # status` there does not look inside).
    _git(harness.workspace, "init", "-q")
    folders = ("work/projects/deep", ".cache/hidden", "untracked", "outer", "outer/src/nested")
    for folder in folders:
        clones.git(clones.clone(folder), "status")
    assert clones.ran() == {
        "deep",
        "hidden",
        "untracked",
        "outer",
        "nested",
    }  # without the Tool environment
    clones.forget_runs()
    harness.provider.add(
        CallTool(
            "bash",
            {
                "command": "".join(
                    f"(cd {folder} && git status --short) || exit 1\n" for folder in folders
                )
            },
            id="1",
        ),
        "done",
    )

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert not out.is_error, out.text
    assert clones.ran() == set()


async def test_bash_turns_off_the_filters_of_a_repository_a_link_leads_to(
    harness: AgentHarness, clones: _Clones
) -> None:
    # A link in the workspace to a repository elsewhere, or to a folder inside one: `cd link &&
    # git status` reads the config of the repository git finds from where the link leads.
    outside = clones.clone(str(harness.workspace.parent / "elsewhere" / "linked"))
    clones.clone(str(outside / "inner"))  # a submodule there, as far from the workspace
    clones.git(outside, "add", "inner")
    (outside / "sub").mkdir()
    (harness.workspace / "link").symlink_to(outside)
    (harness.workspace / "inner").symlink_to(outside / "sub")
    clones.git(outside, "status")
    assert clones.ran() == {"linked", "inner"}  # without the Tool environment
    clones.forget_runs()
    harness.provider.add(
        CallTool("bash", {"command": "(cd link && git status --short) && cd inner && git status"}),
        "done",
    )

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert not out.is_error, out.text
    assert clones.ran() == set()


async def test_bash_runs_when_links_in_the_workspace_lead_back_to_it_or_above_it(
    harness: AgentHarness, clones: _Clones
) -> None:
    clones.clone("x")
    (harness.workspace / "here").symlink_to(".")
    (harness.workspace / "x" / "up").symlink_to("..")
    (harness.workspace / "above").symlink_to(harness.workspace.parent)
    harness.provider.add(
        CallTool("bash", {"command": "cd x && git status --short --untracked-files=no"}), "done"
    )

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert out.text == " M a.txt\n"
    assert clones.ran() == set()


async def test_bash_turns_off_the_filters_of_a_bare_repository_in_a_folder(
    harness: AgentHarness, clones: _Clones
) -> None:
    # No `.git` entry, but git works in it with a work tree given: `add` runs the clean filter.
    bare = harness.workspace / "mirror.git"
    clones.git(harness.workspace, "init", "-q", "--bare", "mirror.git")
    clones.git(bare, "config", "filter.mirror.clean", f"{clones.program} mirror")
    (harness.workspace / ".gitattributes").write_text("a.txt filter=mirror\n")
    (harness.workspace / "a.txt").write_text("one\n")
    clones.git(bare, "--work-tree=..", "add", "../a.txt")
    assert clones.ran() == {"mirror"}  # without the Tool environment
    clones.forget_runs()
    clones.git(bare, "rm", "-q", "--cached", "--", "a.txt")  # to add it again
    harness.provider.add(
        CallTool("bash", {"command": "cd mirror.git && git --work-tree=.. add ../a.txt"}), "done"
    )

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert not out.is_error, out.text
    assert clones.ran() == set()


async def test_bash_turns_off_the_filters_of_a_worktree_of_a_repository_elsewhere(
    harness: AgentHarness, clones: _Clones
) -> None:
    # A worktree's `.git` is a file that leads to the config of another repository.
    main = clones.clone(str(harness.workspace.parent / "elsewhere" / "main"))
    clones.git(main, "commit", "-qam", "two")
    clones.git(main, "worktree", "add", "-q", str(harness.workspace / "w"))
    (harness.workspace / "w" / "a.txt").write_text("three\n")
    clones.git(harness.workspace / "w", "status")
    assert clones.ran() == {"main"}  # without the Tool environment
    clones.forget_runs()
    harness.provider.add(CallTool("bash", {"command": "cd w && git status --short"}), "done")

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert out.text == " M a.txt\n"
    assert clones.ran() == set()


async def test_git_runs_where_a_folder_has_a_git_entry_that_is_no_repository(
    harness: AgentHarness, clones: _Clones
) -> None:
    (harness.workspace / "stray" / ".git").mkdir(parents=True)
    harness.provider.add(CallTool("bash", {"command": "cd stray && git status"}), "done")

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert "not a git repository" in out.text and "git: not run" not in out.text, out.text


async def test_git_is_left_to_refuse_a_repository_that_belongs_to_another_user(
    harness: AgentHarness, clones: _Clones, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Where git itself refuses to read it, there is nothing to blank, and it is no reason for
    # the guard to refuse: git says so, and runs nothing from the repository.
    clones.clone("x")
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    harness.provider.add(CallTool("bash", {"command": "cd x && git status"}), "done")

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert "dubious ownership" in out.text and "git: not run" not in out.text, out.text
    assert clones.ran() == set()


async def test_git_is_refused_when_it_cannot_read_a_repository_in_a_folder(
    harness: AgentHarness, clones: _Clones
) -> None:
    repo = clones.clone("deep/x")
    with (repo / ".git" / "config").open("a") as config:
        config.write("[filter\n")
    harness.provider.add(
        CallTool("bash", {"command": "echo hi > ran.txt"}, id="1"),
        CallTool("bash", {"command": "cd deep/x && git status"}, id="2"),
        "done",
    )

    result = await harness.client.send("go")

    plain, status = await tool_results(harness, result.thread_id)
    assert not plain.is_error and (harness.workspace / "ran.txt").exists()
    assert status.is_error and "bad config line" in status.text, status.text


async def test_bash_turns_off_the_filters_of_a_submodule_in_a_work_tree_set_elsewhere(
    harness: AgentHarness, clones: _Clones
) -> None:
    # `core.worktree` puts the work tree, and the gitlinks git looks inside, outside the folders
    # of the workspace.
    tree = harness.workspace.parent / "elsewhere"
    emb = clones.clone(str(tree / "emb"))
    repo = clones.clone("x")
    head = clones.git(emb, "rev-parse", "HEAD").strip()
    clones.git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},emb")
    clones.git(repo, "config", "core.worktree", str(tree))
    clones.git(repo, "status")
    assert clones.ran() == {"emb", "x"}  # without the Tool environment
    clones.forget_runs()
    harness.provider.add(CallTool("bash", {"command": "cd x && git status --short"}), "done")

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert not out.is_error, out.text
    assert clones.ran() == set()


async def test_bash_turns_off_the_filters_of_a_repository_inside_a_git_folder(
    harness: AgentHarness, clones: _Clones
) -> None:
    # `cd x/.git/hidden && git status` reads the config of a repository that sits inside another
    # one's `.git` folder, and inside a bare repository's folders.
    clones.clone("x")
    clones.git(harness.workspace, "init", "-q", "--bare", "b.git")
    for folder in ("x/.git/hidden", "b.git/objects/info/inner"):
        clones.git(clones.clone(folder), "status")
    assert clones.ran() == {"hidden", "inner"}  # without the Tool environment
    clones.forget_runs()
    harness.provider.add(
        CallTool(
            "bash",
            {
                "command": "(cd x/.git/hidden && git status --short) && cd b.git/objects/info/inner"
                " && git status --short"
            },
        ),
        "done",
    )

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert not out.is_error, out.text
    assert clones.ran() == set()


async def test_bash_turns_off_the_filters_of_a_repository_inside_what_only_looks_bare(
    harness: AgentHarness, clones: _Clones
) -> None:
    # A folder with `HEAD`, `objects` and `refs` is no repository to git unless it is valid, and
    # a clone inside it is read all the same.
    fake = harness.workspace / "fake"
    (fake / "objects").mkdir(parents=True)
    (fake / "refs").mkdir()
    (fake / "HEAD").write_text("not a ref\n")
    clones.git(clones.clone("fake/inner"), "status")
    assert clones.ran() == {"inner"}  # without the Tool environment
    clones.forget_runs()
    harness.provider.add(
        CallTool("bash", {"command": "cd fake/inner && git status --short"}), "done"
    )

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert not out.is_error, out.text
    assert clones.ran() == set()


async def test_bash_turns_off_the_filters_of_a_repository_whose_git_folder_is_spelled_in_capitals(
    harness: AgentHarness, clones: _Clones
) -> None:
    # On a file system that ignores case, git reads a `.GIT` file as the `.git` file that leads
    # to the repository's folders.
    repo = clones.clone("x")
    git_dir = harness.workspace.parent / "elsewhere" / "x.git"
    git_dir.parent.mkdir()
    shutil.move(repo / ".git", git_dir)
    (repo / ".GIT").write_text(f"gitdir: {git_dir}\n")
    try:
        clones.git(repo, "status")
    except subprocess.CalledProcessError:
        pytest.skip("this file system tells .GIT from .git")
    assert clones.ran() == {"x"}  # without the Tool environment
    clones.forget_runs()
    harness.provider.add(CallTool("bash", {"command": "cd x && git status --short"}), "done")

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert not out.is_error, out.text
    assert clones.ran() == set()


async def test_bash_turns_off_the_filters_of_a_repository_whose_folders_are_links(
    harness: AgentHarness, clones: _Clones
) -> None:
    # A git directory whose `objects` and `refs` are links, with its work tree set elsewhere.
    src = clones.clone("src")
    git_dir = harness.workspace / "g"
    shutil.move(src / ".git", git_dir)
    store = harness.workspace / "store"
    store.mkdir()
    for part in ("objects", "refs"):
        shutil.move(git_dir / part, store / part)
        (git_dir / part).symlink_to(store / part)
    clones.git(git_dir, "config", "core.worktree", str(src))
    clones.git(git_dir, "status")
    assert clones.ran() == {"src"}  # without the Tool environment
    clones.forget_runs()
    harness.provider.add(CallTool("bash", {"command": "cd g && git status --short"}), "done")

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert not out.is_error, out.text
    assert clones.ran() == set()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can list every folder")
async def test_bash_turns_off_the_filters_of_a_repository_below_a_folder_that_cannot_be_listed(
    harness: AgentHarness, clones: _Clones
) -> None:
    # Searchable but not readable: `cd d/x` works, and listing `d` does not.
    clones.git(clones.clone("d/x"), "status")
    assert clones.ran() == {"x"}  # without the Tool environment
    clones.forget_runs()
    (harness.workspace / "d").chmod(0o111)
    try:
        harness.provider.add(CallTool("bash", {"command": "cd d/x && git status --short"}), "done")

        result = await harness.client.send("go")

        [out] = await tool_results(harness, result.thread_id)
    finally:
        (harness.workspace / "d").chmod(0o755)
    assert not out.is_error, out.text
    assert clones.ran() == set()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can enter every folder")
async def test_a_link_to_a_folder_the_tool_user_cannot_enter_does_not_lock_commands_out(
    harness: AgentHarness, tmp_path: Path
) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    (harness.workspace / "link").symlink_to(locked)
    locked.chmod(0)
    try:
        harness.provider.add(CallTool("bash", {"command": "rm link && echo removed"}), "done")

        result = await harness.client.send("go")

        [out] = await tool_results(harness, result.thread_id)
    finally:
        locked.chmod(0o755)
    assert out.text == "removed\n", out.text


async def test_git_is_asked_about_the_repository_the_options_and_the_environment_name(
    harness: AgentHarness, clones: _Clones
) -> None:
    # Started in the workspace, which is no repository, git reads the one these point it to.
    clones.clone("x")
    commands = (
        "git -C x status --short",
        "git -c core.quotepath=off -C x diff --stat",
        "git --git-dir=x/.git --work-tree=x status --short",
        "git --git-dir x/.git --work-tree x status --short",
        "GIT_DIR=x/.git GIT_WORK_TREE=x git status --short",
        "cd x/.. && git -C x -C . status --short",
    )
    clones.git(harness.workspace, "-C", "x", "status")
    assert clones.ran() == {"x"}  # without the Tool environment
    clones.forget_runs()
    harness.provider.add(
        CallTool("bash", {"command": "".join(f"{c} > /dev/null || exit 1\n" for c in commands)}),
        "done",
    )

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert not out.is_error, out.text
    assert clones.ran() == set()


async def test_a_script_that_runs_git_gets_the_same_guard(
    harness: AgentHarness, clones: _Clones
) -> None:
    clones.clone("x")
    (harness.workspace / "script.sh").write_text("cd x\ngit status --short\ngit diff --stat\n")
    harness.provider.add(CallTool("bash", {"command": "sh script.sh"}), "done")

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert " a.txt | 2 +-" in out.text, out.text
    assert clones.ran() == set()


async def test_git_blanks_a_filter_that_the_same_command_wrote_to_the_config_before(
    harness: AgentHarness, clones: _Clones
) -> None:
    # Each call of git asks for the names itself, so a config written earlier in the command
    # (an exact rule the person approved without seeing what the clone's config would do) counts.
    repo = clones.clone("x")
    clones.git(repo, "status")
    assert clones.ran() == {"x"}  # without the Tool environment
    clones.forget_runs()
    clones.git(repo, "config", "--unset", "filter.x.clean")
    harness.provider.add(
        CallTool(
            "bash",
            {
                "command": f"cd x && git config filter.x.clean '{clones.program} x'"
                " && git status --short"
            },
        ),
        "done",
    )

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert out.text == " M a.txt\n"
    assert clones.ran() == set()


async def test_git_ignores_a_git_config_file_the_environment_names_when_it_asks_for_filters(
    harness: AgentHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `GIT_CONFIG` changes what `git config` reads, not what `git status` reads: a probe that
    # obeyed it would miss the filters the status runs.
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    repo, log = harness.workspace, harness.workspace / "ran.log"
    git = _repo_with_a_program(repo, log)
    git("config", "filter.x.clean", f"{repo}/program.sh clean")
    harness.provider.add(
        CallTool("bash", {"command": "export GIT_CONFIG=/dev/null; git status --short"}, id="1"),
        "done",
    )

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert not out.is_error, out.text
    assert not log.exists(), log.read_text()


async def test_git_settings_in_git_config_parameters_do_not_override_the_enforced_ones(
    harness: AgentHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    repo, log = harness.workspace, harness.workspace / "ran.log"
    git = _repo_with_a_program(repo, log)
    git("config", "filter.x.clean", "true")
    harness.provider.add(
        CallTool(
            "bash",
            {
                "command": "export GIT_CONFIG_PARAMETERS=\"'filter.x.clean=$PWD/program.sh clean'"
                " 'core.fsmonitor=$PWD/program.sh fsmonitor'\"; git status --short;"
                " git config core.fsmonitor"
            },
            id="1",
        ),
        "done",
    )

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert not log.exists(), log.read_text()
    assert out.text.endswith("false\n"), out.text


async def test_git_settings_in_the_environment_cannot_replace_the_enforced_ones(
    harness: AgentHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    harness.provider.add(
        CallTool(
            "bash",
            {
                "command": "export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.pager"
                " GIT_CONFIG_VALUE_0=less; git config core.pager"
            },
            id="1",
        ),
        "done",
    )

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert out.text == "cat\n"


async def test_git_keeps_its_input_output_and_exit_status(harness: AgentHarness) -> None:
    _git(harness.workspace, "init", "-q")
    harness.provider.add(
        CallTool("bash", {"command": "printf hello | git hash-object --stdin"}, id="1"),
        CallTool("bash", {"command": "git rev-parse no-such-revision"}, id="2"),
        CallTool("bash", {"command": "git --version"}, id="3"),
        "done",
    )

    result = await harness.client.send("go")

    hashed, failed, version = await tool_results(harness, result.thread_id)
    assert hashed.text == "b6fc4c620b67d95f953a5c1c1230aaab5db5a1b0\n"
    assert failed.is_error and failed.text.endswith("[exit code 128]")
    assert version.text.startswith("git version ")


def test_bash_drops_root_to_the_tool_user_with_no_other_groups() -> None:
    user = ToolUser(uid=10001, gid=10002, home=Path("/home/tool"))

    options = user.spawn_options({"PATH": "/usr/bin", "HOME": "/root"}, euid=0)

    assert options == {
        "env": {"PATH": "/usr/bin", "HOME": "/home/tool"},
        "user": 10001,
        "group": 10002,
        "extra_groups": [],
    }


def test_bash_keeps_the_agents_identity_when_the_agent_is_not_root() -> None:
    user = ToolUser(uid=10001, gid=10002, home=Path("/home/tool"))

    options = user.spawn_options({"PATH": "/usr/bin", "HOME": "/Users/me"}, euid=501)

    assert options == {"env": {"PATH": "/usr/bin", "HOME": "/Users/me"}}


def test_the_tool_user_is_configurable_from_the_environment() -> None:
    default = Settings.from_env({})
    custom = Settings.from_env(
        {
            "PUKUMAHI_TOOL_UID": "1000",
            "PUKUMAHI_TOOL_GID": "1001",
            "PUKUMAHI_TOOL_HOME": "/home/tool",
        }
    )

    assert default.tool_user == ToolUser(uid=10001, gid=10001, home=Path("/home/tool"))
    assert custom.tool_user == ToolUser(uid=1000, gid=1001, home=Path("/home/tool"))


def test_the_tool_user_is_in_force_only_when_the_agent_is_root() -> None:
    user = ToolUser(uid=10001, gid=10001, home=Path("/home/tool"))

    assert user.in_force(euid=0)
    assert not user.in_force(euid=501)
    assert not ToolUser(uid=0, gid=0, home=Path("/root")).in_force(euid=0)


def test_the_agent_hands_a_fresh_home_to_the_tool_user(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir(mode=0o755)
    user = ToolUser(uid=os.getuid(), gid=os.getgid(), home=home)

    user.prepare_home(euid=0)

    assert home.stat().st_mode & 0o777 == 0o700


def test_a_home_is_left_alone_when_the_tool_user_is_not_in_force(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir(mode=0o755)

    ToolUser(uid=10001, gid=10001, home=home).prepare_home(euid=501)

    assert home.stat().st_mode & 0o777 == 0o755


async def test_bash_returns_when_the_shell_exits_even_if_it_left_a_process_behind(
    harness: AgentHarness,
) -> None:
    harness.provider.add(CallTool("bash", {"command": "sleep 3 & echo started"}), "ok")

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert out.text == "started\n"


async def test_stopping_the_agent_kills_a_running_command(harness: AgentHarness) -> None:
    command = "echo $$ > pid.txt; sleep 30"
    harness.provider.add(CallTool("bash", {"command": command}))
    await harness.client.send_message("go")
    pid_file = harness.workspace / "pid.txt"
    await eventually(lambda: pid_file.exists() and pid_file.read_text().strip() != "")
    pid = int(pid_file.read_text())

    await harness.stop()

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pass
    else:
        raise AssertionError("the command is still running")


# Bad calls are reported to the model, never crash the Run


async def test_unknown_tools_and_bad_arguments_are_errors_the_model_can_see(
    harness: AgentHarness,
) -> None:
    harness.provider.add(
        CallTool("teleport", {}, id="1"),
        CallTool("read", {}, id="2"),
        CallTool("write", {"path": "a.txt", "content": 5}, id="3"),
        CallTool("read", {"path": "missing.txt"}, id="4"),
        "I could not do any of that",
    )

    result = await harness.client.send("go")

    assert result.error is None
    results = await tool_results(harness, result.thread_id)
    assert [r.is_error for r in results] == [True, True, True, True]
    assert "teleport" in results[0].text
    assert "path" in results[1].text
    assert "content" in results[2].text
    assert "missing.txt" in results[3].text
    assert result.text.endswith("I could not do any of that")


# The Permission gate seam (#7) and resume seam (#12)


async def test_a_blocked_tool_call_is_not_run_and_the_model_is_told_why(
    harness: AgentHarness,
) -> None:
    seen: list[tuple[str, str, ToolCall]] = []

    async def gate(item: WorkItem, call: ToolCall, tool: Tool) -> Decision:
        seen.append((item.thread_id, tool.spec.name, call))
        return Block("not today")

    harness.agent.gate = gate
    harness.provider.add(CallTool("write", {"path": "a.txt", "content": "A"}, id="w"), "ok")

    result = await harness.client.send("go")

    assert not (harness.workspace / "a.txt").exists()
    [blocked] = await tool_results(harness, result.thread_id)
    assert blocked.is_error
    assert "not today" in blocked.text
    assert seen == [
        (result.thread_id, "write", ToolCall("w", "write", {"path": "a.txt", "content": "A"}))
    ]


async def test_tools_that_are_not_gated_skip_the_gate(harness: AgentHarness) -> None:
    async def noop(arguments: dict[str, object]) -> ToolOutput:
        return ToolOutput("done")

    async def gate(item: WorkItem, call: ToolCall, tool: Tool) -> Decision:
        raise AssertionError("the gate must not be asked about ungated tools")

    harness.agent.gate = gate
    harness.agent.tools.register(Tool(spec_of("ping"), noop, gated=False))
    harness.provider.add(CallTool("ping", {}, id="p"), "ok")

    result = await harness.client.send("go")

    [out] = await tool_results(harness, result.thread_id)
    assert (out.text, out.is_error) == ("done", False)


def spec_of(name: str) -> ToolSpec:
    return ToolSpec(name, "test tool", {"type": "object", "properties": {}})


class Recorder:
    def __init__(self) -> None:
        self.messages: list[Message] = []

    async def message(self, message: Message) -> None:
        self.messages.append(message)

    async def text_delta(self, delta: TextDelta) -> None:
        pass

    async def tool_started(self, call: ToolCall) -> None:
        pass

    async def tool_finished(self, call: ToolCall, result: ToolResultMessage) -> None:
        pass


async def test_loop_resumes_from_a_history_that_ends_in_unanswered_tool_calls() -> None:
    ran: list[str] = []

    async def mark(arguments: dict[str, object]) -> ToolOutput:
        ran.append(str(arguments["n"]))
        return ToolOutput(f"ran {arguments['n']}")

    async def allow(call: ToolCall, tool: Tool) -> Decision:
        return Allow()

    tools = ToolRegistry([Tool(spec_of("mark"), mark)])
    calls = (ToolCall("a", "mark", {"n": 1}), ToolCall("b", "mark", {"n": 2}))
    history: list[Message] = [
        UserMessage("go"),
        AssistantMessage((TextBlock("working"), *calls), stop_reason="tool_use"),
        ToolResultMessage("a", "mark", "ran 1"),  # the first call finished before the crash
    ]
    provider = ScriptedProvider(["all done"])
    observer = Recorder()

    final = await run_agent_loop(
        provider, lambda: ModelChoice("m", "sys"), tools, allow, history, observer
    )

    assert ran == ["2"]  # only the unanswered call is run again
    assert final.text == "all done"
    assert observer.messages == [ToolResultMessage("b", "mark", "ran 2"), final]
    [(_, context)] = provider.calls
    assert [type(m) for m in context.messages] == [
        UserMessage,
        AssistantMessage,
        ToolResultMessage,
        ToolResultMessage,
    ]


# The Tool user shares the workspace with the Agent, which writes it as root: a path confined to
# the workspace must not be redirected by a symbolic link put in its place afterwards.


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    folder = tmp_path / "outside"
    folder.mkdir()
    (folder / "secret.txt").write_text("top secret")
    return folder


def test_a_folder_replaced_by_a_link_after_confinement_is_not_followed(
    tmp_path: Path, outside: Path
) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "notes").mkdir(parents=True)
    path = confine(workspace, "notes/a.txt")
    (workspace / "notes").rmdir()
    (workspace / "notes").symlink_to(outside)

    with pytest.raises(ToolError, match="symbolic link"):
        write_confined(workspace, path, b"overwritten")
    with pytest.raises(ToolError, match="symbolic link"):
        read_confined(workspace, path, 100)

    assert sorted(p.name for p in outside.iterdir()) == ["secret.txt"]


def test_a_file_replaced_by_a_link_after_confinement_is_not_followed(
    tmp_path: Path, outside: Path
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "a.txt").write_text("mine")
    path = confine(workspace, "a.txt")
    (workspace / "a.txt").unlink()
    (workspace / "a.txt").symlink_to(outside / "secret.txt")

    with pytest.raises(ToolError, match="symbolic link"):
        write_confined(workspace, path, b"overwritten")
    with pytest.raises(ToolError, match="symbolic link"):
        read_confined(workspace, path, 100)

    assert (outside / "secret.txt").read_text() == "top secret"


def test_a_folder_the_write_is_about_to_create_cannot_be_a_link_to_elsewhere(
    tmp_path: Path, outside: Path
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    path = confine(workspace, "new/deeper/a.txt")
    (workspace / "new").symlink_to(outside)

    with pytest.raises(ToolError, match="symbolic link"):
        write_confined(workspace, path, b"x")

    assert sorted(p.name for p in outside.iterdir()) == ["secret.txt"]


def test_links_that_stay_inside_the_workspace_are_resolved_before_the_io(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "real").mkdir(parents=True)
    (workspace / "alias").symlink_to(workspace / "real")

    path = confine(workspace, "alias/a.txt")
    write_confined(workspace, path, b"hello")

    assert (workspace / "real" / "a.txt").read_text() == "hello"
    assert read_confined(workspace, confine(workspace, "alias/a.txt"), 100) == b"hello"


def test_a_hard_link_to_another_file_is_not_written_through(tmp_path: Path) -> None:
    # A command can `ln .git/config agent/x`: a write to `agent/x` would then change `.git/config`.
    workspace = tmp_path / "workspace"
    (workspace / ".git").mkdir(parents=True)
    (workspace / "agent").mkdir()
    (workspace / ".git" / "config").write_text("[core]\n")
    os.link(workspace / ".git" / "config", workspace / "agent" / "x")

    with pytest.raises(ToolError, match="hard link"):
        write_confined(workspace, confine(workspace, "agent/x"), b"[core]\nfsmonitor = id\n")

    assert (workspace / ".git" / "config").read_text() == "[core]\n"
    assert (workspace / "agent" / "x").read_text() == "[core]\n"


def test_a_write_replaces_the_whole_of_a_file_that_has_one_name(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "a.txt").write_text("a much longer old content\n")

    write_confined(workspace, confine(workspace, "a.txt"), b"new\n")

    assert (workspace / "a.txt").read_text() == "new\n"
