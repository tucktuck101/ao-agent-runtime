"""Issue #26: a Watch the model creates is confirmed by the person, interval included.

Spec #2 story 39 (the Agent never guesses how often to check). A model can make an interval up
(`qwen/qwen3-coder-next` did), and no reading of the person's words can tell it from one they
gave, in any language. So `create_watch` always parks the Run on an Approval naming the target
and the interval; no Watch exists, and nothing is polled, until the person approves.
Driven through the client API with the scripted provider playing the model.
"""

import asyncio

import pytest
from textual.widgets import Input

from pukumahi.client import AgentError
from pukumahi.data.storage import Approval, Task
from pukumahi.harness.messages import ToolResultMessage
from pukumahi.harness.providers.fake import CallTool
from pukumahi.tui import PukumahiApp
from pukumahi.tui.approval import ApprovalPrompt
from tests.support import AgentHarness, eventually

REQUEST = "Watch the notes folder in my workspace and summarise what changed"


def watch(interval: float | None, call_id: str = "w1", folder: str = "notes") -> CallTool:
    arguments: dict[str, object] = {"prompt": "summarise what changed", "folder": folder}
    if interval is not None:
        arguments["interval_seconds"] = interval
    return CallTool("create_watch", arguments, id=call_id)


async def watches(harness: AgentHarness) -> list[Task]:
    return await harness.client.list_tasks()


async def pending(harness: AgentHarness) -> list[Approval]:
    return await harness.client.list_approvals()


async def asked(harness: AgentHarness) -> bool:
    return bool(await pending(harness))


async def created(harness: AgentHarness) -> bool:
    return bool(await watches(harness))


async def next_approval(harness: AgentHarness) -> Approval:
    await eventually(lambda: asked(harness))
    [approval] = await pending(harness)
    return approval


async def tool_results(harness: AgentHarness, thread_id: str) -> list[ToolResultMessage]:
    view = await harness.client.get_thread(thread_id)
    return [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]


@pytest.fixture(autouse=True)
def notes(harness: AgentHarness) -> None:
    (harness.workspace / "notes").mkdir()
    harness.require_approvals()


async def test_an_interval_the_model_made_up_waits_for_the_person_and_nothing_is_polled(
    harness: AgentHarness,
) -> None:
    harness.provider.add(watch(60), "Watching notes every minute.")

    sent = await harness.client.send_message(REQUEST)
    approval = await next_approval(harness)

    assert approval.thread_id == sent.thread_id
    assert approval.subject["summary"] == "Watch folder notes every 1m"
    assert await watches(harness) == []
    (harness.workspace / "notes" / "a.txt").write_text("alpha")
    await harness.clock.advance(3600)
    await asyncio.sleep(0.05)
    assert await watches(harness) == []
    assert len(harness.provider.calls) == 1  # the model is not asked again while waiting


async def test_approving_creates_the_watch_with_that_interval_and_the_run_goes_on(
    harness: AgentHarness,
) -> None:
    harness.provider.add(watch(60), "Watching notes every minute.")

    async with harness.client.send_and_stream(REQUEST) as reply:
        approval = await next_approval(harness)
        assert await watches(harness) == []
        await harness.client.answer_approval(approval.id, "once")
        result = await reply.result()

    assert result.error is None and result.text.endswith("Watching notes every minute.")
    [task] = await watches(harness)
    assert (task.kind, task.status, task.trigger["interval"]) == ("watch", "active", 60)
    assert task.trigger["folder"] == "notes"
    assert task.next_due_at is not None
    assert (task.next_due_at - harness.clock.now()).total_seconds() == 60  # it starts polling now


async def test_denying_leaves_no_watch_and_the_person_can_ask_for_another_interval(
    harness: AgentHarness,
) -> None:
    harness.provider.add(watch(60), watch(1800, "w2"), "Watching notes every 30 minutes.")

    async with harness.client.send_and_stream(REQUEST) as reply:
        approval = await next_approval(harness)
        await harness.client.answer_approval(approval.id, "deny")
        denied = await reply.result()

    assert denied.error is not None
    assert await watches(harness) == []
    [result] = await tool_results(harness, denied.thread_id)
    assert result.is_error and "Denied by the operator" in result.text

    async with harness.client.send_and_stream("every 30 minutes", denied.thread_id) as reply:
        second = await next_approval(harness)
        assert second.id != approval.id
        assert second.subject["summary"] == "Watch folder notes every 30m"
        await harness.client.answer_approval(second.id, "once")
        await reply.result()

    [task] = await watches(harness)
    assert task.trigger["interval"] == 1800


async def test_every_watch_the_model_creates_asks_again_and_cannot_be_always_allowed(
    harness: AgentHarness,
) -> None:
    harness.provider.add(watch(60), "One.", watch(60, "w2"), "Two.")

    first = await harness.client.send_message(REQUEST)
    one = await next_approval(harness)
    with pytest.raises(AgentError, match="cannot be always allowed"):
        await harness.client.answer_approval(one.id, "always")
    await harness.client.answer_approval(one.id, "once")
    await eventually(lambda: created(harness))
    await harness.client.send_message("and again", first.thread_id)
    await eventually(lambda: asked(harness))

    assert len(await watches(harness)) == 1  # the second waits for the person too
    assert not harness.permissions_path.exists()


async def test_the_model_leaving_the_interval_out_is_told_to_ask_and_the_person_is_not(
    harness: AgentHarness,
) -> None:
    harness.provider.add(watch(None), "How often should I check?")

    reply = await harness.client.send(REQUEST)

    assert reply.error is None
    assert await pending(harness) == [] and await watches(harness) == []
    [result] = await tool_results(harness, reply.thread_id)
    assert result.is_error and "has not said how often" in result.text
    assert not any(ch.isdigit() for ch in result.text)  # no number to copy back


async def test_a_watch_that_could_not_be_created_is_not_asked_about(
    harness: AgentHarness,
) -> None:
    harness.provider.add(watch(60, folder="nowhere"), "That folder is not there.")

    reply = await harness.client.send(REQUEST)

    assert await pending(harness) == []
    [result] = await tool_results(harness, reply.thread_id)
    assert result.is_error and "not a folder" in result.text


async def test_a_watch_on_a_url_names_the_url_and_interval(harness: AgentHarness) -> None:
    harness.provider.add(
        CallTool(
            "create_watch",
            {"prompt": "tell me", "url": "https://example.com/feed", "interval_seconds": 5400},
        ),
        "Done.",
    )

    await harness.client.send_message("tell me when example.com/feed changes")
    approval = await next_approval(harness)

    assert approval.subject["summary"] == "Watch url https://example.com/feed every 1h30m"


async def test_a_watch_the_person_creates_with_watch_is_one_step(harness: AgentHarness) -> None:
    result = await harness.cli("send", "/watch notes 10m summarise what changed")

    assert result.code == 0
    assert await pending(harness) == []
    [task] = await watches(harness)
    assert (task.status, task.trigger["interval"]) == ("active", 600)


async def test_the_cli_prompt_shows_the_interval(harness: AgentHarness) -> None:
    harness.provider.add(watch(600), "Watching.")

    result = await harness.cli("send", REQUEST, stdin="y\n")

    assert "approval needed: Watch folder notes every 10m" in result.stderr
    assert "[a] always allow" not in result.stderr
    [task] = await watches(harness)
    assert task.trigger["interval"] == 600


async def test_the_tui_prompt_shows_the_interval_and_n_leaves_no_watch(
    harness: AgentHarness,
) -> None:
    harness.provider.add(watch(600), "Watching.")
    app = PukumahiApp(harness.url, reconnect_delay=0.05)
    async with app.run_test(size=(100, 30)) as pilot:
        await eventually(lambda: app.inbox.threads.highlighted_child is None)
        await pilot.press("n")
        await pilot.press(*REQUEST, "enter")

        await eventually(lambda: len(app.screen.query(ApprovalPrompt)) == 1)
        [prompt] = app.screen.query(ApprovalPrompt)
        assert "Watch folder notes every 10m" in str(prompt.content)
        assert "always" not in str(prompt.content)
        assert app.screen.query_one(Input).value == ""
        await pilot.press("n")
        await eventually(lambda: not app.screen.query(ApprovalPrompt))

    assert await watches(harness) == []
    assert await pending(harness) == []
