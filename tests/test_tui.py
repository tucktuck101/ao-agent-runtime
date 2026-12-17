"""Ticket #6: the full-screen CLI, driven headless with Textual's pilot against a real Agent.

Behaviour (what is unread, what is delivered) is covered through the client API in
`test_inbox.py` / `test_messages_out.py`; these tests cover presentation only.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from textual.pilot import Pilot
from textual.widgets import Collapsible, Input, Markdown, Static

from pukumahi.harness.events import MESSAGE_OUT
from pukumahi.harness.messages import AssistantMessage, TextBlock
from pukumahi.harness.provider import Context, Done, ProviderEvent, TextDelta
from pukumahi.harness.providers.fake import CallTool, Fail, Reply
from pukumahi.tui import PukumahiApp
from pukumahi.tui.approval import ApprovalPrompt
from pukumahi.tui.thread import ThreadScreen
from tests.support import AgentHarness, eventually, take


@asynccontextmanager
async def open_cli(harness: AgentHarness) -> AsyncIterator[tuple[PukumahiApp, Pilot[None]]]:
    app = PukumahiApp(harness.url, reconnect_delay=0.05)
    async with app.run_test(size=(100, 30), notifications=True) as pilot:
        yield app, pilot


def inbox(app: PukumahiApp) -> list[tuple[bool, str]]:
    """(unread, text) of each Inbox row, top to bottom."""
    return [(row.has_class("unread"), str(row.label.content)) for row in app.inbox.rows]


def toasts(app: PukumahiApp) -> list[tuple[str, str]]:
    return [(n.title, n.message) for n in app._notifications]


async def inbox_shows(app: PukumahiApp, count: int) -> None:
    await eventually(
        lambda: (
            len(app.inbox.rows) == count
            and (count == 0 or app.inbox.threads.highlighted_child is not None)
        )
    )


async def all_read(harness: AgentHarness) -> bool:
    return all(not s.unread for s in await harness.client.list_threads())


async def all_delivered(harness: AgentHarness) -> bool:
    return not await harness.agent.outbox.undelivered()


async def shows_one_notification(app: PukumahiApp, text: str) -> None:
    await eventually(lambda: toasts(app) == [("New message", text)])


def thread_screen(app: PukumahiApp) -> ThreadScreen:
    assert isinstance(app.screen, ThreadScreen)
    return app.screen


def live_reply(app: PukumahiApp) -> list[str]:
    """The reply being streamed in, if any."""
    return [str(s.content) for s in app.screen.query(Static) if s.id == "live-reply"]


def reply_texts(app: PukumahiApp) -> list[str]:
    return [m.source for m in app.screen.query(Markdown) if m.has_class("assistant")]


async def test_inbox_lists_threads_by_latest_activity_with_unread_marks(
    harness: AgentHarness,
) -> None:
    harness.provider.add("older reply", "newer reply")
    older = await harness.client.send("older question")
    await harness.clock.advance(60)
    await harness.client.send("newer question")
    await harness.client.mark_read(older.thread_id)

    async with open_cli(harness) as (app, _):
        await inbox_shows(app, 2)

        [(newer_unread, newer_text), (older_unread, older_text)] = inbox(app)
        assert (newer_unread, older_unread) == (True, False)
        assert newer_text.startswith("● newer reply")
        assert older_text.startswith("  older reply")


async def test_opening_a_thread_shows_its_history_and_reading_it_clears_the_unread_mark(
    harness: AgentHarness,
) -> None:
    harness.provider.add("the answer")
    await harness.client.send("the question")

    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 1)
        await pilot.press("enter")
        await eventually(lambda: reply_texts(app) == ["the answer"])
        user = [str(s.content) for s in app.screen.query(Static) if s.has_class("user")]
        assert user == ["the question"]

        await pilot.press("escape")
        await eventually(lambda: inbox(app)[0][0] is False)
    assert await all_read(harness)


async def test_tool_calls_are_collapsed_inline_and_expandable(harness: AgentHarness) -> None:
    (harness.workspace).mkdir(parents=True, exist_ok=True)
    (harness.workspace / "notes.txt").write_text("remember the milk")
    harness.provider.add(
        CallTool("read", {"path": "notes.txt"}, text="Let me look."),
        "It says to remember the milk.",
    )
    await harness.client.send("what is in my notes?")

    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 1)
        await pilot.press("enter")
        await eventually(lambda: bool(app.screen.query(Collapsible)))
        await eventually(lambda: len(reply_texts(app)) == 2)

        [tool] = app.screen.query(Collapsible)
        assert tool.collapsed
        assert tool.title.startswith('read({"path": "notes.txt"})')
        assert reply_texts(app) == ["Let me look.", "It says to remember the milk."]
        # the result is inside the collapsible, not a message of its own
        assert any("remember the milk" in str(s.content) for s in tool.query(Static))

        tool.collapsed = False
        await pilot.pause()
        assert not tool.collapsed


async def test_tool_calls_appear_inline_while_a_reply_is_streaming(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("bash", {"command": "echo hi"}), "All done.")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 0)
        await pilot.press("n")
        await pilot.press(*"run it", "enter")

        await eventually(lambda: reply_texts(app) == ["All done."])

        [tool] = app.screen.query(Collapsible)
        assert tool.collapsed
        assert live_reply(app) == []


async def test_replying_continues_the_thread_with_a_streamed_reply(harness: AgentHarness) -> None:
    harness.provider.add("first answer")
    await harness.client.send("first question")
    release = asyncio.Event()
    harness.agent.provider = StallingProvider(release)

    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 1)
        await pilot.press("enter")
        await eventually(lambda: reply_texts(app) == ["first answer"])

        await pilot.press(*"and then?", "enter")
        await eventually(lambda: live_reply(app) == ["Hello "])  # the first part streamed in
        release.set()
        await eventually(lambda: reply_texts(app) == ["first answer", "Hello world"])
        assert live_reply(app) == []
        assert app.screen.query_one(Input).value == ""

    [summary] = await harness.client.list_threads()
    assert summary.unread is False  # it was read as it arrived
    assert await all_read(harness)
    view = await harness.client.get_thread(summary.thread.id)
    assert [type(m.message).__name__ for m in view.messages] == [
        "UserMessage",
        "AssistantMessage",
        "UserMessage",
        "AssistantMessage",
    ]


async def test_a_new_message_in_another_thread_shows_a_notification(harness: AgentHarness) -> None:
    harness.provider.add("hello from the agent")
    async with open_cli(harness) as (app, _):
        await inbox_shows(app, 0)
        assert toasts(app) == []

        await harness.client.send("hi")  # another CLI talking to the Agent

        await eventually(lambda: len(toasts(app)) == 1)
        assert toasts(app) == [("New message", "hello from the agent")]
        await inbox_shows(app, 1)
        assert inbox(app)[0][0] is True


async def test_messages_for_the_open_thread_stream_in_place_without_a_notification(
    harness: AgentHarness,
) -> None:
    harness.provider.add("first", "second")
    sent = await harness.client.send("one")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 1)
        await pilot.press("enter")
        await eventually(lambda: reply_texts(app) == ["first"])
        toasts_before = toasts(app)

        await harness.client.send("two", sent.thread_id)  # from another CLI

        await eventually(lambda: reply_texts(app) == ["first", "second"])
        assert toasts(app) == toasts_before
        await eventually(lambda: all_read(harness))


async def test_messages_that_arrived_while_no_cli_was_open_replay_as_notifications(
    harness: AgentHarness,
) -> None:
    harness.provider.add("while you were away")
    await harness.client.send("hi")

    async with open_cli(harness) as (app, _):
        await eventually(lambda: toasts(app) == [("New message", "while you were away")])
        await inbox_shows(app, 1)
        assert inbox(app)[0][0] is True  # still unread until the Thread is opened
        await eventually(lambda: all_delivered(harness))

    async with harness.client.events(replay=True) as events:  # the CLI acknowledged it
        harness.provider.add("live one")
        await harness.client.send("again")
        [next_out] = await take(events, 1, types={MESSAGE_OUT})
    assert next_out.data["id"] == 2


async def test_two_clis_show_the_same_inbox_and_notifications(harness: AgentHarness) -> None:
    harness.provider.add("for everyone")
    async with open_cli(harness) as (first, _), open_cli(harness) as (second, __):
        await inbox_shows(first, 0)
        await inbox_shows(second, 0)

        await harness.client.send("hi")

        for app in (first, second):
            await shows_one_notification(app, "for everyone")
            await inbox_shows(app, 1)
        assert inbox(first) == inbox(second)


async def test_a_new_thread_is_started_from_the_inbox(harness: AgentHarness) -> None:
    harness.provider.add("welcome")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 0)

        await pilot.press("n")
        await pilot.press(*"hello", "enter")

        await eventually(lambda: reply_texts(app) == ["welcome"])
        assert toasts(app) == []  # the reply was in the Thread on screen
        [summary] = await harness.client.list_threads()
        assert thread_screen(app).thread_id == summary.thread.id
        await eventually(lambda: all_read(harness))


async def test_the_cli_reconnects_after_the_agent_restarts_and_replays(
    harness: AgentHarness,
) -> None:
    async with open_cli(harness) as (app, _):
        await inbox_shows(app, 0)
        await harness.restart()
        harness.provider.add("after")

        await harness.client.send("hi")

        await eventually(lambda: ("New message", "after") in toasts(app))
        await inbox_shows(app, 1)


class StallingProvider:
    """Says "Hello ", waits for `release`, then says "world"."""

    def __init__(self, release: asyncio.Event) -> None:
        self._release = release

    async def stream(self, model: str, context: Context) -> AsyncIterator[ProviderEvent]:
        yield TextDelta("Hello ")
        await self._release.wait()
        yield TextDelta("world")
        yield Done(AssistantMessage((TextBlock("Hello world"),)))


# Approvals (#7)


def approval_prompts(app: PukumahiApp) -> list[str]:
    return [str(p.content) for p in app.screen.query(ApprovalPrompt)]


async def test_an_approval_shows_inline_and_y_approves_once(harness: AgentHarness) -> None:
    harness.require_approvals()
    (harness.workspace).mkdir(parents=True, exist_ok=True)
    (harness.workspace / "notes.txt").write_text("remember the milk")
    harness.provider.add(CallTool("read", {"path": "notes.txt"}), "It says: milk")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 0)
        await pilot.press("n")
        await pilot.press(*"what do my notes say?", "enter")

        await eventually(lambda: len(approval_prompts(app)) == 1)
        [prompt] = approval_prompts(app)
        assert "read notes.txt" in prompt
        assert "[y] approve once   [a] always allow   [n] deny" in prompt
        assert isinstance(app.focused, ApprovalPrompt)  # keys are not typed into the reply box
        assert app.screen.query_one(Input).value == ""

        await pilot.press("y")
        await eventually(lambda: reply_texts(app) == ["It says: milk"])
        assert approval_prompts(app) == []
        assert isinstance(app.focused, Input)
    assert await harness.client.list_approvals() == []
    assert not harness.permissions_path.exists()


async def test_a_key_adds_the_permission_and_n_denies(harness: AgentHarness) -> None:
    harness.require_approvals()
    harness.provider.add(
        CallTool("bash", {"command": "echo one"}, id="1"),
        "first done",
        CallTool("bash", {"command": "echo two"}, id="2"),
    )
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 0)
        await pilot.press("n")
        await pilot.press(*"go", "enter")
        await eventually(lambda: len(approval_prompts(app)) == 1)
        await pilot.press("a")
        await eventually(lambda: reply_texts(app) == ["first done"])
        assert "echo one" in harness.permissions_path.read_text()

        await pilot.press(*"again", "enter")
        await eventually(lambda: len(approval_prompts(app)) == 1)
        assert "echo two" in approval_prompts(app)[0]
        await pilot.press("n")
        await eventually(
            lambda: any(
                "echo two" in str(s.content) and "Denied" in str(s.content)
                for s in app.screen.query(Static)
                if s.has_class("error")
            )
        )
        assert approval_prompts(app) == []
    assert await harness.client.list_approvals() == []
    assert "echo two" not in harness.permissions_path.read_text()


async def test_a_background_approval_notifies_and_waits_in_the_thread(
    harness: AgentHarness,
) -> None:
    harness.require_approvals()
    harness.provider.add(CallTool("bash", {"command": "gh issue list"}), "3 issues are open")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 0)
        await harness.client.send_message("how many issues?")  # not from this CLI

        await eventually(lambda: ("Approval needed", "bash: gh issue list") in toasts(app))
        await inbox_shows(app, 1)
        assert inbox(app)[0][0] is True  # unread

        await pilot.press("enter")
        await eventually(lambda: len(approval_prompts(app)) == 1)
        await pilot.press("y")
        await eventually(lambda: reply_texts(app) == ["3 issues are open"])
        await eventually(lambda: all_delivered(harness))


async def test_an_approval_answered_elsewhere_leaves_the_screen(harness: AgentHarness) -> None:
    harness.require_approvals()
    harness.provider.add(CallTool("bash", {"command": "echo hi"}), "ok")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 0)
        await pilot.press("n")
        await pilot.press(*"go", "enter")
        await eventually(lambda: len(approval_prompts(app)) == 1)

        [approval] = await harness.client.list_approvals()
        await harness.client.answer_approval(approval.id, "deny")  # another CLI

        await eventually(lambda: approval_prompts(app) == [])


async def test_a_run_started_by_a_task_appears_in_the_open_inbox_with_a_notification(
    harness: AgentHarness,
) -> None:
    """Ticket #9: a Timer firing while the CLI is open adds a Thread and raises a Notification."""
    harness.provider.add("Y is done")
    await harness.client.create_timer("do Y", in_seconds=60)

    async with open_cli(harness) as (app, _):
        await inbox_shows(app, 0)
        await harness.clock.advance(60)

        await inbox_shows(app, 1)
        await shows_one_notification(app, "Y is done")
        assert inbox(app)[0][1].startswith("● Y is done")


async def test_a_failed_thread_is_marked_in_the_inbox_and_notified(harness: AgentHarness) -> None:
    harness.provider.add(Fail("quota exhausted"), Fail("quota exhausted"), Fail("quota exhausted"))
    async with open_cli(harness) as (app, _):
        await inbox_shows(app, 0)

        await harness.elapsing(harness.client.send("hi"))

        await eventually(lambda: len(toasts(app)) == 1)
        assert toasts(app) == [("Thread failed", "Failed after 3 attempts: quota exhausted")]
        await eventually(lambda: inbox(app)[0][1].startswith("● [failed] you: hi"))


async def test_a_restart_that_resumed_a_run_shows_a_notification(harness: AgentHarness) -> None:
    harness.provider.add(Reply("never delivered", gate=asyncio.Event()), "picked up again")
    await harness.client.send_message("hi")
    await eventually(lambda: len(harness.provider.calls) == 1)

    await harness.restart()

    async with open_cli(harness) as (app, _):
        await eventually(lambda: [t for t, _ in toasts(app)] == ["Run resumed", "New message"])


async def test_typing_slash_retry_in_a_failed_thread_runs_it_again(harness: AgentHarness) -> None:
    harness.provider.add(Fail("quota exhausted"), Fail("quota exhausted"), Fail("quota exhausted"))
    failed = await harness.elapsing(harness.client.send("hi"))
    harness.provider.add("all fixed")

    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 1)
        await pilot.press("enter")
        await pilot.press(*"/retry", "enter")

        await eventually(lambda: reply_texts(app) == ["all fixed"])

    assert not (await harness.client.get_thread(failed.thread_id)).thread.failed


async def test_deleting_the_thread_under_an_approval_prompt_leaves_it_without_error(
    harness: AgentHarness,
) -> None:
    harness.require_approvals()
    harness.provider.add(CallTool("read", {"path": "notes.txt"}), "done")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 0)
        await pilot.press("n")
        await pilot.press(*"read it", "enter")
        await eventually(lambda: len(approval_prompts(app)) == 1)
        [approval] = await harness.client.list_approvals()

        await harness.client.delete_thread(approval.thread_id)

        await eventually(lambda: app.open_thread is None)
        await inbox_shows(app, 0)
    assert await harness.client.list_approvals() == []
