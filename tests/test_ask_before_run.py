"""Ticket #11: ask before each Run.

Driven through the client API and the `pukumahi` command line with the scripted provider and
the harness's `ManualClock`. A Task set to ask posts an Approval to the Run's own Thread when
it fires and starts the Run only once the person approves. A newer firing replaces a pending
Approval (noted in the old Thread) unless the Task keeps it and skips the new firing.
"""

import pytest

from pukumahi.client import AgentClient, AgentError
from pukumahi.data.storage import Approval, Task
from pukumahi.harness.events import APPROVAL_RESOLVED, MESSAGE_OUT, REPLY_DONE, REPLY_FAILED
from pukumahi.harness.messages import AssistantMessage, ToolResultMessage, UserMessage
from pukumahi.harness.providers.fake import CallTool
from tests.support import AgentHarness, eventually, take
from tests.test_tui import approval_prompts, inbox_shows, open_cli, reply_texts, toasts

EVERY_MINUTE = "* * * * *"


async def pass_time(harness: AgentHarness, seconds: float) -> None:
    await harness.clock.advance(seconds)
    await harness.agent.scheduler.tick()

    async def settled() -> bool:
        now = harness.clock.now()
        return all(t.next_due_at is None or t.next_due_at > now for t in await tasks(harness))

    await eventually(settled)


async def tasks(harness: AgentHarness) -> list[Task]:
    return await harness.client.list_tasks()


async def pending(harness: AgentHarness) -> list[Approval]:
    return await harness.client.list_approvals()


async def thread_texts(client: AgentClient, thread_id: str) -> list[str]:
    view = await client.get_thread(thread_id)
    texts = []
    for stored in view.messages:
        message = stored.message
        assert isinstance(message, UserMessage | AssistantMessage)
        texts.append(message.text)
    return texts


async def run_threads(harness: AgentHarness) -> list[str]:
    """Threads in the Inbox, oldest first (every one of them was started by a Run)."""
    return [s.thread.id for s in reversed(await harness.client.list_threads())]


async def settled_reply(harness: AgentHarness, thread_id: str, count: int = 2) -> list[str]:
    async def done() -> bool:
        return len(await thread_texts(harness.client, thread_id)) >= count

    await eventually(done)
    return await thread_texts(harness.client, thread_id)


# Asking first


async def test_a_message_in_a_thread_waiting_on_a_run_approval_is_refused(
    harness: AgentHarness,
) -> None:
    """Replying would start a Run of the Task's prompt before it was approved, and approving
    later would run it a second time."""
    harness.provider.add("the run")
    await harness.client.create_timer("do Y", in_seconds=60, ask_before_run=True)
    await pass_time(harness, 60)
    [thread] = await run_threads(harness)

    with pytest.raises(AgentError, match="waiting for your Approval"):
        await harness.client.send_message("hello?", thread)

    assert harness.provider.calls == []
    [approval] = await pending(harness)
    await harness.client.answer_approval(approval.id, "once")
    assert await settled_reply(harness, thread) == ["do Y", "the run"]
    assert len(harness.provider.calls) == 1


async def test_a_task_set_to_ask_posts_an_approval_in_the_runs_thread_and_does_not_start(
    harness: AgentHarness,
) -> None:
    harness.provider.add("never used")
    task = await harness.client.create_timer("do Y", in_seconds=60, ask_before_run=True)
    assert task.ask_before_run and not task.skip_if_pending

    async with harness.client.events() as events:
        await pass_time(harness, 60)
        [out] = await take(events, 1, types={MESSAGE_OUT})

    [approval] = await pending(harness)
    [thread] = await run_threads(harness)
    assert approval.kind == "run" and approval.state == "pending"
    assert approval.thread_id == thread
    assert approval.subject["summary"] == "run task #1: do Y"
    assert approval.subject["task_id"] == task.id
    assert (out.thread_id, out.data["kind"], out.data["approval_id"]) == (
        thread,
        "approval",
        approval.id,
    )
    assert out.data["summary"] == approval.subject["summary"]
    assert await thread_texts(harness.client, thread) == ["do Y"]
    assert harness.provider.calls == []
    [summary] = await harness.client.list_threads()
    assert summary.unread


async def test_approving_starts_the_run_and_its_result_reaches_the_person(
    harness: AgentHarness,
) -> None:
    harness.provider.add("did Y")
    await harness.client.create_timer("do Y", in_seconds=60, ask_before_run=True)
    await pass_time(harness, 60)
    [approval] = await pending(harness)

    async with harness.client.events() as events:
        answered = await harness.client.answer_approval(approval.id, "once")
        got = await take(events, 2, types={REPLY_DONE, MESSAGE_OUT})

    out = next(e for e in got if e.type == MESSAGE_OUT)
    done = next(e for e in got if e.type == REPLY_DONE)
    assert answered.state == "approved"
    assert done.thread_id == approval.thread_id
    assert out.data["kind"] == "message"
    assert await thread_texts(harness.client, approval.thread_id) == ["do Y", "did Y"]
    asked = [m.text for m in harness.provider.calls[0][1].messages if isinstance(m, UserMessage)]
    assert asked == ["do Y"]
    assert await pending(harness) == []


async def test_denying_ends_the_run_without_a_model_call(harness: AgentHarness) -> None:
    harness.provider.add("never used")
    await harness.client.create_timer("do Y", in_seconds=60, ask_before_run=True)
    await pass_time(harness, 60)
    [approval] = await pending(harness)

    async with harness.client.events() as events:
        answered = await harness.client.answer_approval(approval.id, "deny")
        [failed] = await take(events, 1, types={REPLY_FAILED})

    assert answered.state == "denied"
    assert failed.thread_id == approval.thread_id
    assert "denied" in failed.data["error"]
    texts = await thread_texts(harness.client, approval.thread_id)
    assert texts[0] == "do Y" and len(texts) == 2 and "denied" in texts[1]
    assert harness.provider.calls == []
    assert await pending(harness) == []


async def test_a_run_approval_cannot_be_always_allowed(harness: AgentHarness) -> None:
    await harness.client.create_timer("do Y", in_seconds=60, ask_before_run=True)
    await pass_time(harness, 60)
    [approval] = await pending(harness)

    with pytest.raises(AgentError, match="cannot be always allowed"):
        await harness.client.answer_approval(approval.id, "always")

    assert [a.id for a in await pending(harness)] == [approval.id]


async def test_a_pending_run_approval_survives_a_restart(harness: AgentHarness) -> None:
    harness.provider.add("did Y")
    await harness.client.create_timer("do Y", in_seconds=60, ask_before_run=True)
    await pass_time(harness, 60)
    [approval] = await pending(harness)
    await harness.restart()

    assert [a.id for a in await pending(harness)] == [approval.id]
    await harness.client.answer_approval(approval.id, "once")

    assert await settled_reply(harness, approval.thread_id) == ["do Y", "did Y"]


async def test_a_task_not_set_to_ask_runs_straight_away(harness: AgentHarness) -> None:
    harness.provider.add("did Y")
    await harness.client.create_timer("do Y", in_seconds=60)
    await pass_time(harness, 60)

    [thread] = await run_threads(harness)

    assert await settled_reply(harness, thread) == ["do Y", "did Y"]
    assert await pending(harness) == []


# A pending Approval at the next firing


async def test_by_default_a_pending_approval_is_dropped_and_replaced_by_the_new_runs(
    harness: AgentHarness,
) -> None:
    harness.provider.add("did X")
    await harness.client.create_schedule(EVERY_MINUTE, "check X", ask_before_run=True)
    await pass_time(harness, 60)
    [first] = await pending(harness)

    async with harness.client.events() as events:
        await pass_time(harness, 60)
        [resolved] = await take(events, 1, types={APPROVAL_RESOLVED})

    [second] = await pending(harness)
    old, new = await run_threads(harness)
    assert (first.thread_id, second.thread_id) == (old, new)
    assert second.id != first.id and second.kind == "run"
    assert resolved.data["approval"]["id"] == first.id
    assert resolved.data["approval"]["state"] == "dropped"
    old_texts = await thread_texts(harness.client, old)
    assert old_texts[0] == "check X" and len(old_texts) == 2
    assert "dropped" in old_texts[1] and "new run" in old_texts[1]
    assert await thread_texts(harness.client, new) == ["check X"]
    assert harness.provider.calls == []

    await harness.client.answer_approval(second.id, "once")
    assert await settled_reply(harness, new) == ["check X", "did X"]


async def test_a_dropped_approval_cannot_be_answered(harness: AgentHarness) -> None:
    await harness.client.create_schedule(EVERY_MINUTE, "check X", ask_before_run=True)
    await pass_time(harness, 60)
    [first] = await pending(harness)
    await pass_time(harness, 60)

    with pytest.raises(AgentError, match="already answered"):
        await harness.client.answer_approval(first.id, "once")


async def test_an_answered_approval_is_not_dropped_by_the_next_firing(
    harness: AgentHarness,
) -> None:
    harness.provider.add("did X once")
    await harness.client.create_schedule(EVERY_MINUTE, "check X", ask_before_run=True)
    await pass_time(harness, 60)
    [first] = await pending(harness)
    await harness.client.answer_approval(first.id, "once")
    old = first.thread_id
    assert await settled_reply(harness, old) == ["check X", "did X once"]

    await pass_time(harness, 60)

    assert await thread_texts(harness.client, old) == ["check X", "did X once"]
    [second] = await pending(harness)
    assert second.thread_id != old


async def test_approvals_never_pile_up_over_many_firings(harness: AgentHarness) -> None:
    await harness.client.create_schedule(EVERY_MINUTE, "check X", ask_before_run=True)
    for _ in range(5):
        await pass_time(harness, 60)

    assert len(await pending(harness)) == 1
    assert len(await run_threads(harness)) == 5


async def test_keep_and_skip_keeps_the_pending_approval_and_skips_the_new_firing(
    harness: AgentHarness,
) -> None:
    harness.provider.add("did X")
    task = await harness.client.create_schedule(
        EVERY_MINUTE, "check X", ask_before_run=True, skip_if_pending=True
    )
    assert task.ask_before_run and task.skip_if_pending
    await pass_time(harness, 60)
    [first] = await pending(harness)

    await pass_time(harness, 60)
    await pass_time(harness, 60)

    [still] = await pending(harness)
    assert still.id == first.id
    assert await run_threads(harness) == [first.thread_id]
    assert await thread_texts(harness.client, first.thread_id) == ["check X"]
    [current] = await tasks(harness)
    assert current.run_count == 1
    assert current.next_due_at is not None and current.next_due_at > harness.clock.now()

    # Once it is answered the next firing asks again
    await harness.client.answer_approval(first.id, "once")
    await settled_reply(harness, first.thread_id)
    await pass_time(harness, 60)
    [fresh] = await pending(harness)
    assert fresh.id != first.id
    assert len(await run_threads(harness)) == 2


async def test_skip_if_pending_does_not_need_ask_before_run(harness: AgentHarness) -> None:
    task = await harness.client.create_schedule(EVERY_MINUTE, "check X", skip_if_pending=True)

    assert (task.ask_before_run, task.skip_if_pending) == (False, True)
    assert [(t.id, t.skip_if_pending) for t in await tasks(harness)] == [(task.id, True)]


# A Run parked on a Tool's Approval is replaced the same way


async def parked_runs(harness: AgentHarness) -> list[Approval]:
    return [a for a in await pending(harness) if a.kind == "tool"]


async def test_a_run_parked_on_a_tool_approval_is_dropped_and_replaced_at_the_next_firing(
    harness: AgentHarness,
) -> None:
    harness.require_approvals()
    harness.provider.add(
        CallTool("bash", {"command": "gh issue list"}, id="1"),
        CallTool("bash", {"command": "gh issue list"}, id="2"),
    )
    await harness.client.create_schedule(EVERY_MINUTE, "check issues")
    await pass_time(harness, 60)
    await eventually(lambda: _one_parked(harness))
    [first] = await parked_runs(harness)

    async with harness.client.events() as events:
        await pass_time(harness, 60)
        [resolved] = await take(events, 1, types={APPROVAL_RESOLVED})
    await eventually(lambda: _one_parked(harness, other_than=first.id))

    [second] = await parked_runs(harness)
    assert resolved.data["approval"]["id"] == first.id
    assert resolved.data["approval"]["state"] == "dropped"
    assert second.thread_id != first.thread_id
    view = await harness.client.get_thread(first.thread_id)
    kinds = [type(m.message).__name__ for m in view.messages]
    assert kinds == ["UserMessage", "AssistantMessage", "ToolResultMessage", "AssistantMessage"]
    result, note = view.messages[2].message, view.messages[3].message
    assert isinstance(result, ToolResultMessage) and result.is_error
    assert isinstance(note, AssistantMessage) and "dropped" in note.text
    with pytest.raises(AgentError, match="already answered"):
        await harness.client.answer_approval(first.id, "once")
    assert len(harness.provider.calls) == 2  # the dropped Run did not continue


async def test_approvals_of_parked_runs_never_pile_up_over_many_firings(
    harness: AgentHarness,
) -> None:
    harness.require_approvals()
    harness.provider.add(*[CallTool("bash", {"command": "gh issue list"}) for _ in range(4)])
    await harness.client.create_schedule(EVERY_MINUTE, "check issues")
    for count in range(1, 5):
        await pass_time(harness, 60)
        await eventually(lambda: _parked_runs_after(harness, count))

    assert len(await parked_runs(harness)) == 1
    assert len(await run_threads(harness)) == 4


async def test_keep_and_skip_also_keeps_a_run_parked_on_a_tool_approval(
    harness: AgentHarness,
) -> None:
    harness.require_approvals()
    harness.provider.add(CallTool("bash", {"command": "gh issue list"}, id="1"), "unused")
    await harness.client.create_schedule(EVERY_MINUTE, "check issues", skip_if_pending=True)
    await pass_time(harness, 60)
    await eventually(lambda: _one_parked(harness))
    [first] = await parked_runs(harness)

    await pass_time(harness, 60)
    await pass_time(harness, 60)

    assert [a.id for a in await parked_runs(harness)] == [first.id]
    assert await run_threads(harness) == [first.thread_id]
    assert len(harness.provider.calls) == 1


async def _one_parked(harness: AgentHarness, other_than: int | None = None) -> bool:
    parked = await parked_runs(harness)
    return len(parked) == 1 and parked[0].id != other_than


async def _parked_runs_after(harness: AgentHarness, firings: int) -> bool:
    return len(harness.provider.calls) == firings and len(await parked_runs(harness)) == 1


# Watches


async def test_a_watch_set_to_ask_posts_an_approval_with_what_changed(
    harness: AgentHarness,
) -> None:
    folder = harness.workspace / "notes"
    folder.mkdir()
    (folder / "a.txt").write_text("alpha")
    harness.provider.add("summary")
    task = await harness.client.create_watch("summarise", 60, folder="notes", ask_before_run=True)
    assert task.ask_before_run
    await pass_time(harness, 60)  # baseline
    assert await pending(harness) == []

    (folder / "b.txt").write_text("bravo")
    await pass_time(harness, 60)

    [approval] = await pending(harness)
    first = (await thread_texts(harness.client, approval.thread_id))[0]
    assert first.startswith("summarise\n\n") and "Added: b.txt" in first
    assert harness.provider.calls == []

    await harness.client.answer_approval(approval.id, "once")
    texts = await settled_reply(harness, approval.thread_id)
    assert texts[1] == "summary"
    assert "Added: b.txt" in str(harness.provider.calls[0][1].messages[0])


async def test_a_watch_replaces_a_pending_approval_by_default(harness: AgentHarness) -> None:
    folder = harness.workspace / "notes"
    folder.mkdir()
    (folder / "a.txt").write_text("alpha")
    await harness.client.create_watch("summarise", 60, folder="notes", ask_before_run=True)
    await pass_time(harness, 60)
    (folder / "b.txt").write_text("bravo")
    await pass_time(harness, 60)
    [first] = await pending(harness)

    (folder / "c.txt").write_text("charlie")
    await pass_time(harness, 60)

    [second] = await pending(harness)
    old, new = await run_threads(harness)
    assert (first.thread_id, second.thread_id) == (old, new)
    assert "dropped" in (await thread_texts(harness.client, old))[-1]
    assert "Added: c.txt" in (await thread_texts(harness.client, new))[0]


async def test_a_watch_that_keeps_and_skips_does_not_fire_again_for_a_skipped_change(
    harness: AgentHarness,
) -> None:
    folder = harness.workspace / "notes"
    folder.mkdir()
    (folder / "a.txt").write_text("alpha")
    await harness.client.create_watch(
        "summarise", 60, folder="notes", ask_before_run=True, skip_if_pending=True
    )
    await pass_time(harness, 60)
    (folder / "b.txt").write_text("bravo")
    await pass_time(harness, 60)
    [first] = await pending(harness)

    (folder / "c.txt").write_text("charlie")
    await pass_time(harness, 60)  # skipped: the Approval is still waiting
    [still] = await pending(harness)
    assert still.id == first.id
    assert await run_threads(harness) == [first.thread_id]

    await harness.client.answer_approval(first.id, "deny")
    await pass_time(harness, 60)  # the skipped change is not seen again
    assert await pending(harness) == []
    assert await run_threads(harness) == [first.thread_id]


# Setting it: plain language and flags


async def test_the_model_sets_ask_before_run_from_a_plain_language_request(
    harness: AgentHarness,
) -> None:
    harness.provider.add(
        CallTool(
            "create_schedule",
            {
                "cron": "0 8 * * 1-5",
                "prompt": "check X",
                "ask_before_run": True,
                "skip_if_pending": True,
            },
        ),
        "Created.",
    )

    result = await harness.client.send("every weekday at 8 check X, but ask me before each run")

    assert result.error is None
    [task] = await tasks(harness)
    assert task.ask_before_run and task.skip_if_pending


async def test_the_model_is_told_about_the_setting_by_every_create_tool(
    harness: AgentHarness,
) -> None:
    harness.provider.add("hello")
    await harness.client.send("hi")

    specs = {spec.name: spec for spec in harness.provider.calls[0][1].tools}
    for name in ("create_schedule", "create_timer", "create_watch"):
        properties = specs[name].parameters["properties"]
        assert properties["ask_before_run"]["type"] == "boolean"
        assert properties["skip_if_pending"]["type"] == "boolean"


async def test_the_slash_commands_take_flags(harness: AgentHarness) -> None:
    (harness.workspace / "notes").mkdir()

    schedule = await harness.cli("send", f"/schedule --ask {EVERY_MINUTE} check X")
    timer = await harness.cli("send", "/timer --ask --skip-if-pending 30m do Y")
    watch = await harness.cli("send", "/watch --ask notes 10m summarise")
    plain = await harness.cli("send", "/timer 30m do Z")

    assert [r.code for r in (schedule, timer, watch, plain)] == [0, 0, 0, 0]
    flags = [(t.kind, t.ask_before_run, t.skip_if_pending) for t in await tasks(harness)]
    assert flags == [
        ("schedule", True, False),
        ("timer", True, True),
        ("watch", True, False),
        ("timer", False, False),
    ]
    assert "asks first" in timer.stdout and "asks first" not in plain.stdout


async def test_the_slash_flags_are_checked(harness: AgentHarness) -> None:
    unknown = await harness.cli("send", "/timer --ask --nope 30m do Y")

    assert unknown.code == 2 and "--nope" in unknown.stderr
    assert await tasks(harness) == []


async def test_list_shows_which_tasks_ask_first(harness: AgentHarness) -> None:
    await harness.client.create_timer("do Y", in_seconds=60, ask_before_run=True)
    await harness.client.create_schedule(
        EVERY_MINUTE, "check X", ask_before_run=True, skip_if_pending=True
    )
    await harness.client.create_timer("do Z", in_seconds=60)

    listing = (await harness.cli("send", "/list")).stdout.splitlines()

    assert "asks first" in listing[0] and "keeps pending" not in listing[0]
    assert "asks first" in listing[1] and "keeps pending" in listing[1]
    assert "asks first" not in listing[2]


# The full-screen CLI


async def test_the_cli_notifies_of_a_runs_approval_and_y_starts_the_run(
    harness: AgentHarness,
) -> None:
    harness.provider.add("did Y")
    await harness.client.create_timer("do Y", in_seconds=60, ask_before_run=True)
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 0)
        await pass_time(harness, 60)

        await eventually(lambda: ("Approval needed", "run task #1: do Y") in toasts(app))
        await inbox_shows(app, 1)
        await pilot.press("enter")
        await eventually(lambda: len(approval_prompts(app)) == 1)
        assert "[y] approve once   [n] deny" in approval_prompts(app)[0]

        await pilot.press("y")
        await eventually(lambda: reply_texts(app) == ["did Y"])
    assert await pending(harness) == []
