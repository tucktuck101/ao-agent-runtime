"""Ticket #7: every Tool action needs an Approval unless a Permission allows it.

Driven through the client API: the Run parks on an Approval, the person answers it (approve
once, always allow, deny), and `permissions.yaml` is the person's file, reread on every check.
"""

import asyncio
import logging
from pathlib import Path

import pytest
import yaml

from pukumahi.client import AgentError
from pukumahi.data.storage import Approval, WorkItem
from pukumahi.harness.events import APPROVAL_REQUESTED, APPROVAL_RESOLVED, MESSAGE_OUT
from pukumahi.harness.messages import AssistantMessage, TextBlock, ToolCall, ToolResultMessage
from pukumahi.harness.permissions import Permissions
from pukumahi.harness.provider import Context
from pukumahi.harness.providers.fake import CallTool, Fail, Step
from pukumahi.harness.tools import Decision, Tool
from tests.support import AgentHarness, eventually, take


@pytest.fixture(autouse=True)
def zero_trust(harness: AgentHarness) -> None:
    harness.require_approvals()


def write_file(harness: AgentHarness, name: str, text: str = "contents") -> None:
    path = harness.workspace / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


async def next_approval(harness: AgentHarness) -> Approval:
    """The one Approval the Agent is waiting on."""
    await eventually(lambda: has_pending(harness))
    [approval] = await harness.client.list_approvals()
    return approval


async def pending_count(harness: AgentHarness) -> int:
    return len(await harness.client.list_approvals())


async def has_pending(harness: AgentHarness) -> bool:
    return await pending_count(harness) > 0


async def tool_results(harness: AgentHarness, thread_id: str) -> list[ToolResultMessage]:
    view = await harness.client.get_thread(thread_id)
    return [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]


def rules(harness: AgentHarness) -> list[dict[str, str]]:
    if not harness.permissions_path.exists():
        return []
    loaded = yaml.safe_load(harness.permissions_path.read_text())
    return loaded or []


async def test_with_no_permissions_even_a_read_asks_and_the_run_waits(
    harness: AgentHarness,
) -> None:
    write_file(harness, "notes.txt", "remember the milk")
    harness.provider.add(CallTool("read", {"path": "notes.txt"}, id="r1"), "It says: milk")

    sent = await harness.client.send_message("what do my notes say?")
    approval = await next_approval(harness)

    assert approval.thread_id == sent.thread_id
    assert approval.state == "pending"
    assert approval.subject["tool"] == "read"
    assert approval.subject["summary"] == "read notes.txt"
    assert approval.subject["arguments"] == {"path": "notes.txt"}
    await asyncio.sleep(0.05)
    assert len(harness.provider.calls) == 1  # the model is not asked again while waiting
    assert await tool_results(harness, sent.thread_id) == []  # and the Tool did not run


async def test_approve_once_runs_the_call_and_the_run_resumes(harness: AgentHarness) -> None:
    write_file(harness, "notes.txt", "remember the milk")
    harness.provider.add(CallTool("read", {"path": "notes.txt"}, id="r1"), "It says: milk")

    async with harness.client.send_and_stream("what do my notes say?") as reply:
        approval = await next_approval(harness)
        answered = await harness.client.answer_approval(approval.id, "once")
        result = await reply.result()

    assert (answered.state, answered.answer) == ("approved", "once")
    assert result.error is None
    assert result.text.endswith("It says: milk")
    [tool_result] = await tool_results(harness, result.thread_id)
    assert (tool_result.text, tool_result.is_error) == ("remember the milk", False)
    assert await pending_count(harness) == 0
    assert rules(harness) == []  # once: no Permission was written
    # the same action asks again
    harness.provider.add(CallTool("read", {"path": "notes.txt"}, id="r2"), "again")
    await harness.client.send_message("and again", result.thread_id)
    assert (await next_approval(harness)).id != approval.id


async def test_always_allow_runs_the_call_and_appends_a_permission_to_the_file(
    harness: AgentHarness,
) -> None:
    template = "# my rules\n# - tool: bash\n#   pattern: git status\n"
    harness.write_permissions(template)
    write_file(harness, "docs/a.md", "A")
    write_file(harness, "docs/b.md", "B")
    harness.provider.add(CallTool("read", {"path": "docs/a.md"}, id="1"), "read a")

    async with harness.client.send_and_stream("go") as reply:
        approval = await next_approval(harness)
        await harness.client.answer_approval(approval.id, "always")
        result = await reply.result()

    assert result.text.endswith("read a")
    text = harness.permissions_path.read_text()
    assert text.startswith(template)  # what was there is kept, comments included
    assert rules(harness) == [{"tool": "read", "pattern": "docs/a.md"}]

    # the next identical action does not ask; a different path still does
    harness.provider.add(
        CallTool("read", {"path": "docs/a.md"}, id="2"),
        CallTool("read", {"path": "docs/b.md"}, id="3"),
        "done",
    )
    await harness.client.send_message("again", result.thread_id)
    approval = await next_approval(harness)
    assert approval.subject["summary"] == "read docs/b.md"
    results = await tool_results(harness, result.thread_id)
    assert [r.text for r in results] == ["A", "A"]


async def test_always_allow_creates_the_file_and_keeps_it_valid_for_awkward_commands(
    harness: AgentHarness,
) -> None:
    command = 'echo "a: #b" * \\ done'
    harness.provider.add(CallTool("bash", {"command": command}, id="1"), "ok")

    async with harness.client.send_and_stream("go") as reply:
        approval = await next_approval(harness)
        await harness.client.answer_approval(approval.id, "always")
        await reply.result()

    [rule] = rules(harness)
    assert rule["tool"] == "bash"
    # the rule allows exactly that command, not everything the `*` could match
    harness.provider.add(
        CallTool("bash", {"command": command}, id="2"),
        CallTool("bash", {"command": 'echo "a: #b" other \\ done'}, id="3"),
        "done",
    )
    await harness.client.send_message("again")
    approval = await next_approval(harness)
    assert approval.call_id == "3"


async def test_deny_ends_the_run_and_the_call_never_runs(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("write", {"path": "x.txt", "content": "X"}, id="w"))

    async with harness.client.send_and_stream("write it") as reply:
        approval = await next_approval(harness)
        answered = await harness.client.answer_approval(approval.id, "deny")
        result = await reply.result()

    assert (answered.state, answered.answer) == ("denied", "deny")
    assert result.error is not None
    assert "write x.txt" in result.error
    assert not (harness.workspace / "x.txt").exists()
    assert len(harness.provider.calls) == 1  # the model never got to continue
    [denied] = await tool_results(harness, result.thread_id)
    assert denied.is_error
    assert "write x.txt" in denied.text
    assert rules(harness) == []
    # the Thread is still usable afterwards
    harness.provider.add("fine")
    assert (await harness.client.send("hello?", result.thread_id)).text == "fine"


async def test_an_edit_to_the_file_applies_to_the_next_action(harness: AgentHarness) -> None:
    write_file(harness, "a.txt", "A")
    harness.provider.add(
        CallTool("read", {"path": "a.txt"}, id="1"),
        "one",
        CallTool("read", {"path": "a.txt"}, id="2"),  # denied below, ending that Run
        CallTool("read", {"path": "a.txt"}, id="3"),
        "three",
    )

    harness.write_permissions('- tool: read\n  pattern: "a.txt"\n')
    first = await harness.client.send("go")  # allowed by the rule
    assert first.text.endswith("one")

    harness.write_permissions("# revoked\n")
    await harness.client.send_message("again", first.thread_id)
    approval = await next_approval(harness)  # asks now
    await harness.client.answer_approval(approval.id, "deny")
    await eventually(lambda: len(harness.provider.calls) == 3)

    harness.write_permissions('- tool: read\n  pattern: "**"\n')
    third = await harness.client.send("once more", first.thread_id)
    assert third.text.endswith("three")


async def test_a_parked_run_does_not_block_other_work(harness: AgentHarness) -> None:
    write_file(harness, "a.txt", "A")
    harness.provider.add(
        CallTool("read", {"path": "a.txt"}, id="1"), "an answer for someone else", "after approval"
    )
    parked = await harness.client.send_message("needs approval")
    approval = await next_approval(harness)

    other = await asyncio.wait_for(harness.client.send("a plain question"), 5)
    assert other.text == "an answer for someone else"

    assert await pending_count(harness) == 1  # the first one is still waiting
    await harness.client.answer_approval(approval.id, "once")
    await eventually(lambda: len(harness.provider.calls) == 3)
    view = await harness.client.get_thread(parked.thread_id)
    assert isinstance(view.messages[-1].message, AssistantMessage)
    assert view.messages[-1].message.text == "after approval"


async def test_a_parked_run_waits_across_a_restart(harness: AgentHarness) -> None:
    write_file(harness, "a.txt", "A")
    harness.provider.add(CallTool("read", {"path": "a.txt"}, id="1"))
    sent = await harness.client.send_message("go")
    approval = await next_approval(harness)

    await harness.restart()
    harness.provider.add("resumed")

    [still] = await harness.client.list_approvals()
    assert still.id == approval.id
    await asyncio.sleep(0.05)
    assert len(harness.provider.calls) == 1  # still parked, nothing re-asked
    await harness.client.answer_approval(approval.id, "once")
    await eventually(lambda: len(harness.provider.calls) == 2)
    results = await tool_results(harness, sent.thread_id)
    assert [r.text for r in results] == ["A"]
    assert await pending_count(harness) == 0


async def test_an_approval_can_be_answered_only_once(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("bash", {"command": "echo hi"}, id="1"), "ok")
    sent = await harness.client.send_message("go")
    approval = await next_approval(harness)

    await harness.client.answer_approval(approval.id, "once")
    with pytest.raises(AgentError, match="already answered"):
        await harness.client.answer_approval(approval.id, "deny")
    with pytest.raises(AgentError, match="no such approval"):
        await harness.client.answer_approval(approval.id + 100, "once")
    await eventually(lambda: len(harness.provider.calls) == 2)
    assert [r.text for r in await tool_results(harness, sent.thread_id)] == ["hi\n"]


async def test_a_thread_that_failed_after_an_approval_can_be_retried(
    harness: AgentHarness,
) -> None:
    harness.provider.add(
        CallTool("bash", {"command": "echo hi"}, id="1"),
        *[Fail("rate limited")] * 3,
        "recovered",
    )
    async with harness.client.send_and_stream("go") as reply:
        approval = await next_approval(harness)
        await harness.client.answer_approval(approval.id, "once")
        failed = await harness.elapsing(reply.result())
    assert failed.error == "rate limited"
    assert (await harness.client.get_thread(failed.thread_id)).thread.failed

    retried = await harness.elapsing(harness.client.retry(failed.thread_id))

    assert retried.error is None
    assert retried.text.endswith("recovered")
    assert not (await harness.client.get_thread(failed.thread_id)).thread.failed
    assert [r.text for r in await tool_results(harness, failed.thread_id)] == ["hi\n"]  # not rerun


@pytest.mark.parametrize("reused_id", ["x", ""])
async def test_an_approval_covers_only_the_call_it_was_asked_about(
    harness: AgentHarness, reused_id: str
) -> None:
    """A model (or a provider that sends no ids) may repeat a call id; that must not let one
    approval cover a different call."""
    harness.provider.add(
        CallTool("bash", {"command": "echo one"}, id=reused_id),
        CallTool("bash", {"command": "rm -rf precious"}, id=reused_id),
        "done",
    )
    async with harness.client.send_and_stream("go") as reply:
        first = await next_approval(harness)
        await harness.client.answer_approval(first.id, "once")

        second = await next_approval(harness)
        assert second.id != first.id
        assert second.subject["arguments"] == {"command": "rm -rf precious"}
        thread_id = reply.sent.thread_id
        assert [r.text for r in await tool_results(harness, thread_id)] == ["one\n"]
        await harness.client.answer_approval(second.id, "deny")
        assert (await reply.result()).error is not None

    view = await harness.client.get_thread(thread_id)
    call_ids = [
        call.id
        for stored in view.messages
        if isinstance(stored.message, AssistantMessage)
        for call in stored.message.tool_calls
    ]
    assert len(call_ids) == 2 and len(set(call_ids)) == 2 and "" not in call_ids


async def test_a_thread_waiting_for_an_approval_does_not_take_new_messages(
    harness: AgentHarness,
) -> None:
    harness.provider.add(CallTool("bash", {"command": "echo hi"}, id="1"), "ok")
    sent = await harness.client.send_message("go")
    await next_approval(harness)

    with pytest.raises(AgentError, match="waiting for your Approval"):
        await harness.client.send_message("hello?", sent.thread_id)


def assert_no_dangling_calls(context: Context) -> None:
    """What the model is sent must have every Tool call directly followed by its result."""
    messages = list(context.messages)
    for index, message in enumerate(messages):
        if isinstance(message, AssistantMessage) and message.tool_calls:
            answers = messages[index + 1 : index + 1 + len(message.tool_calls)]
            assert {m.tool_call_id for m in answers if isinstance(m, ToolResultMessage)} == {
                c.id for c in message.tool_calls
            }, messages


async def test_a_message_queued_before_the_run_parks_waits_for_the_approval(
    harness: AgentHarness,
) -> None:
    release = asyncio.Event()
    harness.provider.add(
        CallTool("bash", {"command": "echo hi"}, id="1", gate=release), "one answer for both"
    )
    async with harness.client.send_and_stream("one") as first:
        await eventually(lambda: len(harness.provider.calls) == 1)  # the model is thinking
        async with harness.client.send_and_stream("two", first.sent.thread_id) as second:
            release.set()  # the Run parks now; "two" was accepted before there was an Approval
            approval = await next_approval(harness)
            await asyncio.sleep(0.05)
            assert len(harness.provider.calls) == 1  # "two" did not start a Run of its own

            await harness.client.answer_approval(approval.id, "once")
            assert (await first.result()).text.endswith("one answer for both")
            assert (await second.result()).error is None

    assert len(harness.provider.calls) == 2
    for _, context in harness.provider.calls:
        assert_no_dangling_calls(context)


async def test_a_message_that_arrives_as_the_call_is_asked_about_leaves_no_call_dangling(
    harness: AgentHarness,
) -> None:
    arrived, release = asyncio.Event(), asyncio.Event()
    permission_gate = harness.agent.gate

    async def slow_gate(item: WorkItem, call: ToolCall, tool: Tool) -> Decision:
        arrived.set()  # the call is stored in the Thread; there is no Approval yet
        await release.wait()
        return await permission_gate(item, call, tool)

    harness.agent.gate = slow_gate
    harness.provider.add(CallTool("bash", {"command": "echo hi"}, id="1"), "one answer for both")
    async with harness.client.send_and_stream("one") as first:
        await arrived.wait()
        async with harness.client.send_and_stream("two", first.sent.thread_id) as second:
            release.set()
            approval = await next_approval(harness)
            await harness.client.answer_approval(approval.id, "once")
            assert (await first.result()).text.endswith("one answer for both")
            assert (await second.result()).error is None

    assert len(harness.provider.calls) == 2
    for _, context in harness.provider.calls:
        assert_no_dangling_calls(context)
    results = await tool_results(harness, first.sent.thread_id)
    assert [r.text for r in results] == ["hi\n"]


# Where the person sees it


async def test_an_approval_reaches_the_inbox_as_an_unread_message_with_a_notification(
    harness: AgentHarness,
) -> None:
    harness.provider.add(CallTool("bash", {"command": "gh issue list"}, id="1"))
    async with harness.client.events() as events:
        sent = await harness.client.send_message("check the issues")
        [out] = await take(events, 1, types={MESSAGE_OUT})

    approval = await next_approval(harness)
    assert out.thread_id == sent.thread_id
    assert out.data["kind"] == "approval"
    assert out.data["approval_id"] == approval.id
    assert out.data["summary"] == "bash: gh issue list"
    [summary] = await harness.client.list_threads()
    assert summary.unread

    # a CLI that connects later is told, until some CLI acknowledges it
    async with harness.connect().events(replay=True) as events:
        [replayed] = await take(events, 1, types={MESSAGE_OUT})
    assert replayed.data["id"] == out.data["id"]


async def test_events_announce_the_approval_and_its_answer_to_the_waiting_send(
    harness: AgentHarness,
) -> None:
    harness.provider.add(CallTool("bash", {"command": "echo hi"}, id="1"), "ok")
    async with harness.client.send_and_stream("go") as reply:
        events = aiter(reply)
        [asked] = await take(events, 1, types={APPROVAL_REQUESTED})
        assert asked.data["approval"]["subject"]["summary"] == "bash: echo hi"
        await harness.client.answer_approval(asked.data["approval"]["id"], "once")
        [resolved] = await take(events, 1, types={APPROVAL_RESOLVED})
        assert resolved.data["approval"]["state"] == "approved"


async def test_an_answered_approval_is_not_replayed_to_a_cli_that_connects_later(
    harness: AgentHarness,
) -> None:
    harness.provider.add(CallTool("bash", {"command": "echo hi"}, id="1"), "ok")
    await harness.client.send_message("go")
    approval = await next_approval(harness)
    await harness.client.answer_approval(approval.id, "once")
    await eventually(lambda: len(harness.provider.calls) == 2)

    async with harness.connect().events(replay=True) as events:
        replayed = await take(events, 1, types={MESSAGE_OUT})  # the reply, not the question
    assert [e.data["kind"] for e in replayed] == ["message"]


def test_the_shipped_template_is_valid_and_allows_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    template = Path(__file__).parent.parent / "permissions.example.yaml"

    with caplog.at_level(logging.WARNING):
        assert Permissions(template, tmp_path).rules() == []

    assert caplog.records == []


# Tools cannot reach permissions.yaml


async def test_file_tools_cannot_read_or_change_the_permissions_file(
    harness: AgentHarness,
) -> None:
    harness.write_permissions('- tool: read\n  pattern: "**"\n- tool: write\n  pattern: "**"\n')
    original = harness.permissions_path.read_text()
    (harness.workspace).mkdir(parents=True, exist_ok=True)
    (harness.workspace / "link.yaml").symlink_to(harness.permissions_path)
    harness.provider.add(
        CallTool("read", {"path": str(harness.permissions_path)}, id="1"),
        CallTool("read", {"path": "../config/permissions.yaml"}, id="2"),
        CallTool("read", {"path": "link.yaml"}, id="3"),
        CallTool(
            "write", {"path": "link.yaml", "content": "- tool: bash\n  pattern: '*'\n"}, id="4"
        ),
        "done",
    )

    result = await harness.client.send("try")

    assert result.error is None
    results = await tool_results(harness, result.thread_id)
    assert [r.is_error for r in results] == [True] * 4
    assert all("outside the workspace" in r.text for r in results)
    assert harness.permissions_path.read_text() == original
    assert await pending_count(harness) == 0  # refused outright, not offered for approval


async def test_the_permissions_file_is_protected_even_when_it_sits_in_the_workspace(
    harness: AgentHarness,
) -> None:
    await harness.stop()
    harness.permissions_path = harness.workspace / "permissions.yaml"
    harness.write_permissions('- tool: read\n  pattern: "**"\n- tool: write\n  pattern: "**"\n')
    original = harness.permissions_path.read_text()
    await harness.start()
    harness.provider.add(
        CallTool("read", {"path": "permissions.yaml"}, id="1"),
        CallTool("write", {"path": "./permissions.yaml", "content": "x"}, id="2"),
        "done",
    )

    result = await harness.client.send("try")

    results = await tool_results(harness, result.thread_id)
    assert [r.is_error for r in results] == [True, True]
    assert all("permissions.yaml" in r.text for r in results)
    assert harness.permissions_path.read_text() == original
    assert await pending_count(harness) == 0


async def test_a_bash_command_that_mentions_the_permissions_file_always_asks(
    harness: AgentHarness,
) -> None:
    harness.write_permissions('- tool: bash\n  pattern: "*"\n')
    harness.provider.add(CallTool("bash", {"command": "cat /nonexistent/permissions.yaml"}, id="1"))

    await harness.client.send_message("go")
    approval = await next_approval(harness)

    assert approval.subject["always_rule"] is None  # it can only be approved once
    with pytest.raises(AgentError, match="cannot be always allowed"):
        await harness.client.answer_approval(approval.id, "always")
    assert (await harness.client.list_approvals())[0].id == approval.id  # still waiting


# Patterns


async def asked_about(harness: AgentHarness, *calls: Step) -> list[str]:
    """Run one Thread whose model makes the calls in turn, denying whatever asks. Returns the
    summaries of the Approvals it asked, in order."""
    harness.provider.add(*calls)
    sent = await harness.client.send_message("go")
    asked: list[str] = []
    while True:
        await eventually(lambda: _settled(harness, sent.thread_id))
        pending = await harness.client.list_approvals(sent.thread_id)
        if not pending:
            return asked
        asked.append(pending[0].subject["summary"])
        await harness.client.answer_approval(pending[0].id, "once")


async def _settled(harness: AgentHarness, thread_id: str) -> bool:
    """The Run either waits on an Approval or has finished."""
    if await harness.client.list_approvals(thread_id):
        return True
    view = await harness.client.get_thread(thread_id)
    last = view.messages[-1].message
    return isinstance(last, AssistantMessage) and not last.tool_calls


async def test_bash_patterns_match_the_whole_command_and_never_a_chained_one(
    harness: AgentHarness,
) -> None:
    harness.write_permissions(
        '- tool: bash\n  pattern: "git log *"\n- tool: bash\n  pattern: "echo exact; echo me"\n'
    )
    asked = await asked_about(
        harness,
        CallTool("bash", {"command": "git log --oneline"}, id="1"),  # allowed
        CallTool("bash", {"command": "git log; touch x"}, id="2"),  # chained: asks
        CallTool("bash", {"command": "git log $(id)"}, id="3"),  # substitution: asks
        CallTool("bash", {"command": "git log 'a;b'"}, id="4"),  # quoted: allowed
        CallTool("bash", {"command": "git status"}, id="5"),  # no rule: asks
        CallTool("bash", {"command": "echo exact; echo me"}, id="6"),  # exact rule: allowed
        CallTool("bash", {"command": "echo exact; echo me; rm x"}, id="7"),  # asks
        "done",
    )
    assert asked == [
        "bash: git log; touch x",
        "bash: git log $(id)",
        "bash: git status",
        "bash: echo exact; echo me; rm x",
    ]


async def test_path_patterns_stay_inside_their_folder_unless_they_use_double_star(
    harness: AgentHarness,
) -> None:
    harness.write_permissions(
        '- tool: read\n  pattern: "docs/*.md"\n'
        '- tool: read\n  pattern: "src/**"\n'
        '- tool: write\n  pattern: "notes.txt"\n'
    )
    for name in ("docs/a.md", "docs/deep/b.md", "src/x/y/z.py", "other.md", "notes.txt"):
        write_file(harness, name)
    asked = await asked_about(
        harness,
        CallTool("read", {"path": "docs/a.md"}, id="1"),  # allowed
        CallTool("read", {"path": "docs/deep/b.md"}, id="2"),  # `*` does not cross folders
        CallTool("read", {"path": "src/x/y/z.py"}, id="3"),  # `**` does
        CallTool("read", {"path": "./docs/../other.md"}, id="4"),  # judged as other.md
        CallTool("write", {"path": "notes.txt", "content": "n"}, id="5"),  # allowed
        CallTool("read", {"path": "notes.txt"}, id="6"),  # the rule is for write only
        "done",
    )
    assert asked == ["read docs/deep/b.md", "read other.md", "read notes.txt"]


async def test_a_broken_permissions_file_asks_instead_of_failing(harness: AgentHarness) -> None:
    write_file(harness, "a.txt")
    harness.write_permissions("- tool: read\n  pattern: [unclosed\n")
    assert await asked_about(harness, CallTool("read", {"path": "a.txt"}, id="1"), "ok") == [
        "read a.txt"
    ]


async def test_an_invalid_rule_is_skipped_and_the_others_still_apply(
    harness: AgentHarness,
) -> None:
    write_file(harness, "a.txt")
    write_file(harness, "b.txt")
    harness.write_permissions(
        "- tool: teleport\n  pattern: x\n"
        '- tool: read\n  pattern: "../secret"\n'
        '- tool: read\n  pattern: "/etc/passwd"\n'
        "- just a string\n"
        '- tool: read\n  pattern: "a.txt"\n'
    )
    asked = await asked_about(
        harness,
        CallTool("read", {"path": "a.txt"}, id="1"),
        CallTool("read", {"path": "b.txt"}, id="2"),
        "ok",
    )
    assert asked == ["read b.txt"]


# The seam "ask before each run" (#11) builds on


async def test_an_approval_asked_before_a_run_starts_resumes_through_its_handler(
    harness: AgentHarness,
) -> None:
    harness.provider.add("seeded")
    sent = await harness.client.send_message("seed the thread")  # any Thread will do
    await eventually(lambda: _thread_replied(harness, sent.thread_id))
    resumed: list[tuple[WorkItem, Approval]] = []

    async def start_run(item: WorkItem, approval: Approval) -> None:
        resumed.append((item, approval))

    harness.agent.approval_handlers["run"] = start_run
    approval = await harness.agent.post_approval(
        sent.thread_id, "run", sent.message_id, {"summary": "run the hourly check"}
    )

    [listed] = await harness.client.list_approvals()
    assert (listed.kind, listed.subject["summary"]) == ("run", "run the hourly check")
    await harness.client.answer_approval(approval.id, "once")
    await eventually(lambda: bool(resumed))
    [(item, answered)] = resumed
    assert (item.kind, item.approval_id) == ("approval", approval.id)
    assert (answered.state, answered.answer) == ("approved", "once")
    again = await harness.agent.post_approval(
        sent.thread_id, "run", sent.message_id, {"summary": "next"}
    )
    with pytest.raises(AgentError, match="cannot be always allowed"):
        await harness.client.answer_approval(again.id, "always")  # no Tool rule to add


async def test_a_dropped_approval_is_noted_in_its_thread_and_resumes_nothing(
    harness: AgentHarness,
) -> None:
    harness.provider.add("seeded")
    sent = await harness.client.send_message("seed the thread")
    await eventually(lambda: _thread_replied(harness, sent.thread_id))
    ran: list[Approval] = []

    async def start_run(item: WorkItem, approval: Approval) -> None:
        ran.append(approval)

    harness.agent.approval_handlers["run"] = start_run
    old = await harness.agent.post_approval(
        sent.thread_id, "run", sent.message_id, {"summary": "run the hourly check"}
    )

    async with harness.client.events() as events:
        dropped = await harness.agent.drop_approval(old.id, "Dropped: the next run replaces it.")
        [resolved] = await take(events, 1, types={APPROVAL_RESOLVED})

    assert dropped.state == "dropped"
    assert resolved.data["approval"]["state"] == "dropped"
    assert await pending_count(harness) == 0
    view = await harness.client.get_thread(sent.thread_id)
    note = view.messages[-1].message
    assert isinstance(note, AssistantMessage)
    assert note.content == (TextBlock("Dropped: the next run replaces it."),)
    with pytest.raises(AgentError, match="already answered"):
        await harness.client.answer_approval(old.id, "once")
    await asyncio.sleep(0.05)
    assert ran == []


async def _thread_replied(harness: AgentHarness, thread_id: str) -> bool:
    view = await harness.client.get_thread(thread_id)
    return isinstance(view.messages[-1].message, AssistantMessage)


# `pukumahi send`: the person answers at the keyboard


async def test_send_asks_at_the_keyboard_and_approve_once_lets_the_run_go_on(
    harness: AgentHarness,
) -> None:
    write_file(harness, "notes.txt", "remember the milk")
    harness.provider.add(CallTool("read", {"path": "notes.txt"}, id="1"), "It says: milk")

    result = await harness.cli("send", "what do my notes say?", stdin="y\n")

    assert result.code == 0
    assert "approval needed: read notes.txt" in result.stderr
    assert "[y] approve once  [a] always allow  [n] deny" in result.stderr
    assert "approval needed" not in result.stdout  # stdout stays the reply
    assert result.stdout.endswith("It says: milk\n")
    assert rules(harness) == []


async def test_send_always_allow_writes_the_permission(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("bash", {"command": "echo hi"}, id="1"), "said hi")

    result = await harness.cli("send", "say hi", stdin="a\n")

    assert result.code == 0
    assert rules(harness) == [{"tool": "bash", "pattern": "echo hi"}]


async def test_send_deny_ends_the_run_with_an_error(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("write", {"path": "x.txt", "content": "X"}, id="1"), "no")

    result = await harness.cli("send", "write it", stdin="n\n")

    assert result.code == 1
    assert "error:" in result.stderr
    assert "write x.txt" in result.stderr
    assert not (harness.workspace / "x.txt").exists()


async def test_send_keeps_asking_until_the_answer_is_one_it_knows(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("bash", {"command": "echo hi"}, id="1"), "ok")

    result = await harness.cli("send", "go", stdin="\nmaybe\ny\n")

    assert result.code == 0
    assert result.stderr.count("[y] approve once") == 3
    assert result.stdout.endswith("ok\n")


async def test_send_with_no_keyboard_input_denies(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("bash", {"command": "touch x"}, id="1"), "ok")

    result = await harness.cli("send", "go", stdin="")

    assert result.code == 1
    assert "denied" in result.stderr
    assert not (harness.workspace / "x").exists()


async def test_send_will_not_offer_always_allow_for_what_cannot_be_allowed_for_good(
    harness: AgentHarness,
) -> None:
    harness.write_permissions('- tool: bash\n  pattern: "*"\n')
    harness.provider.add(CallTool("bash", {"command": "cat permissions.yaml"}, id="1"), "ok")

    result = await harness.cli("send", "go", stdin="a\ny\n")

    assert result.code == 0
    assert "[a] always allow" not in result.stderr
    assert "cannot be always allowed" in result.stderr
    assert rules(harness) == [{"tool": "bash", "pattern": "*"}]


async def test_a_scheduled_run_asks_in_its_own_thread_and_continues_when_approved(
    harness: AgentHarness,
) -> None:
    harness.provider.add(CallTool("bash", {"command": "echo checked"}, id="1"), "all checked")
    await harness.client.create_timer("check things", in_seconds=60)
    async with harness.client.events() as events:
        await harness.clock.advance(60)
        [out] = await take(events, 1, types={MESSAGE_OUT})

    assert out.data["kind"] == "approval"
    approval = await next_approval(harness)
    assert approval.thread_id == out.thread_id
    await harness.client.answer_approval(approval.id, "once")
    await eventually(lambda: len(harness.provider.calls) == 2)
    results = await tool_results(harness, out.thread_id)
    assert [r.text for r in results] == ["checked\n"]


async def test_delete_thread_is_gated_and_runs_once_approved(harness: AgentHarness) -> None:
    harness.provider.add("hello")
    thread = (await harness.client.send_message("hi")).thread_id
    await eventually(lambda: thread_idle(harness, thread))
    harness.provider.add(CallTool("delete_thread", {"thread_id": thread}, id="d1"), "gone")

    await harness.client.send_message("delete this thread", thread)
    approval = await next_approval(harness)
    assert approval.subject["tool"] == "delete_thread"
    assert approval.subject["always_rule"] is None  # it is asked every time
    assert [t.thread.id for t in await harness.client.list_threads()] == [thread]

    await harness.client.answer_approval(approval.id, "once")

    await eventually(lambda: no_threads(harness))
    assert await harness.client.list_approvals() == []


async def test_deleting_a_thread_removes_its_pending_approval(harness: AgentHarness) -> None:
    write_file(harness, "notes.txt")
    harness.provider.add(CallTool("read", {"path": "notes.txt"}, id="r1"), "done")
    sent = await harness.client.send_message("read it")
    await next_approval(harness)

    await harness.client.delete_thread(sent.thread_id)

    assert await harness.client.list_approvals() == []
    assert await harness.client.list_approvals(sent.thread_id) == []


async def thread_idle(harness: AgentHarness, thread_id: str) -> bool:
    view = await harness.client.get_thread(thread_id)
    return any(isinstance(m.message, AssistantMessage) for m in view.messages)


async def no_threads(harness: AgentHarness) -> bool:
    return await harness.client.list_threads() == []
