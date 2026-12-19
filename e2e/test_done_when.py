"""The nine "Done when" scenarios of docs/milestones/m1-walking-skeleton.md, end to end.

Each test starts the Agent in its production container on Colima (empty state, empty
`permissions.yaml`) and acts as the person: `pukumahi send`, the full-screen interface, the
client API and the folders on the Mac. The model is the rule-script fake provider
(`PUKUMAHI_FAKE_SCRIPT`), GitHub is a stand-in `gh`: no real model, no network.

Run with `make e2e` (needs `colima start`).
"""

import asyncio
from collections.abc import AsyncIterator, Callable

import yaml
from textual.widgets import Collapsible, Markdown

from e2e.stack import (
    FAKE_TOKEN,
    Stack,
    clear_of_the_hour,
    eventually,
    eventually_now,
    new_approval,
    send_until_failed,
)
from pukumahi.client import AgentClient
from pukumahi.data.storage import Approval, ThreadSummary
from pukumahi.harness.events import Event
from pukumahi.harness.messages import AssistantMessage, UserMessage
from pukumahi.harness.wire import ThreadView
from pukumahi.tui import PukumahiApp
from pukumahi.tui.approval import ApprovalPrompt


def reply_texts(view: ThreadView) -> list[str]:
    return [m.message.text for m in view.messages if isinstance(m.message, AssistantMessage)]


async def inbox_thread(client: AgentClient, containing: str) -> ThreadSummary | None:
    """The Inbox entry whose latest message contains `containing`."""
    for summary in await client.list_threads():
        message = summary.last_message.message
        if isinstance(message, AssistantMessage) and containing in message.text:
            return summary
    return None


# -- 1 ---------------------------------------------------------------------------------------


async def test_1_the_agent_runs_in_a_container_and_keeps_running_with_the_cli_closed(
    stack: Stack,
) -> None:
    assert stack.inspect("{{.State.Status}} {{.State.Health.Status}}") == "running healthy"
    stack.write_script(
        [
            {"user": "are you there", "reply": "Yes, still here."},
            {"user": "ping", "reply": "Pong from a timer."},
        ]
    )

    # A message goes in and the CLI exits; the Agent answers with no CLI open.
    sent = stack.cli("send", "--no-wait", "are you there?")
    assert sent.returncode == 0
    thread_id = sent.stdout.strip()
    async with stack.client() as client:
        await eventually(lambda: _answered(client, thread_id, "Yes, still here."), what="the reply")
        # nobody was watching, so it waits as unread
        [summary] = await client.list_threads()
        assert summary.unread

        # A Timer set now fires after every CLI has gone.
        await client.create_timer("ping", in_seconds=3)
    await asyncio.sleep(6)
    async with stack.client() as client:
        fired = await eventually(lambda: inbox_thread(client, "Pong from a timer."))
        assert fired.unread
    assert stack.inspect("{{.State.Status}} {{.RestartCount}}") == "running 0"


async def _answered(client: AgentClient, thread_id: str, text: str) -> bool:
    return text in reply_texts(await client.get_thread(thread_id))


# -- 2 ---------------------------------------------------------------------------------------


async def test_2_the_tui_chat_streams_replies_with_tool_calls_inline(stack: Stack) -> None:
    (stack.workspace / "hello.txt").write_text("hi")
    stack.write_permissions("- tool: bash\n  pattern: ls\n")
    stack.write_script(
        [
            {
                "user": "what is in the workspace",
                "after": 0,
                "text": "Let me look. ",
                "call": {"name": "bash", "arguments": {"command": "ls"}},
            },
            {"user": "what is in the workspace", "after": 1, "reply": "It holds: {result}"},
        ]
    )

    async with stack.client() as watcher:
        deltas: list[str] = []
        async with watcher.events() as events:

            async def collect() -> None:
                async for event in events:
                    if event.type == "reply.delta":
                        deltas.append(event.data["text"])

            collecting = asyncio.create_task(collect())
            app = PukumahiApp(stack.url, reconnect_delay=0.2)
            async with app.run_test(size=(110, 32), notifications=True) as pilot:
                await eventually_now(lambda: app.inbox.threads is not None, within=15)
                await pilot.press("n")
                await pilot.press(*"what is in the workspace?", "enter")

                def replies() -> list[str]:
                    return [
                        m.source for m in app.screen.query(Markdown) if m.has_class("assistant")
                    ]

                await eventually_now(lambda: any("hello.txt" in r for r in replies()), within=30)
                assert replies()[0].startswith("Let me look.")
                [tool] = app.screen.query(Collapsible)
                assert tool.collapsed
                assert tool.title.startswith("bash(")
            collecting.cancel()
    assert len(deltas) > 3  # streamed in pieces, not one block


# -- 3 ---------------------------------------------------------------------------------------


async def test_3_send_prints_the_reply(stack: Stack) -> None:
    stack.write_script([{"user": "hello", "reply": "Hello, operator, how can I help?"}])

    result = stack.cli("send", "hello")

    assert result.returncode == 0
    assert result.stdout == "Hello, operator, how can I help?\n"
    assert result.stderr.startswith("thread: ")


# -- 4 ---------------------------------------------------------------------------------------

ISSUES = "gh issue list --repo tucktuck101/pukumahi"
ISSUES_PROMPT = "Read the open GitHub issues for pukumahi and report how many are open right now"


async def test_4_an_hourly_schedule_asks_before_each_run(stack: Stack) -> None:
    await clear_of_the_hour()
    stack.write_permissions(f"- tool: bash\n  pattern: {ISSUES}\n")  # the Run's own gh is allowed
    stack.write_script(_issues_script())

    async with stack.client() as client:
        # The request in plain language creates the Schedule: hourly, asking first.
        chat = await client.send(
            "Go read the GitHub open issues for pukumahi and tell me how many are open right "
            "now, every hour, ask for approval before each run"
        )
        assert chat.error is None
        [task] = await client.list_tasks()
        assert (task.kind, task.trigger["cron"], task.prompt) == (
            "schedule",
            "0 * * * *",
            ISSUES_PROMPT,
        )
        assert task.ask_before_run and not task.skip_if_pending
        assert "asks first" in stack.cli("send", "/list").stdout

        async with client.events() as events:
            notices: list[Event] = []

            async def collect() -> None:
                async for event in events:
                    if event.type == "message.out" and event.data["kind"] == "approval":
                        notices.append(event)

            collecting = asyncio.create_task(collect())

            async def noticed(approval: Approval) -> None:
                # the Notification arrives on the stream just after the Approval is listed
                await eventually_now(
                    lambda: bool(notices) and notices[-1].thread_id == approval.thread_id,
                    within=10,
                    what="the Notification",
                )

            # firing 1 (an hour passes): an Approval in the Inbox, with a Notification, and
            # nothing has run
            await client.advance_clock(3600)
            first = await eventually(lambda: new_approval(client, set()), within=30)
            assert first.kind == "run"
            await noticed(first)
            assert [n.thread_id for n in notices] == [first.thread_id]
            assert reply_texts(await client.get_thread(first.thread_id)) == []

            # firing 2, unanswered: it replaces the first
            await client.advance_clock(3600)
            second = await eventually(lambda: new_approval(client, {first.thread_id}), within=30)
            assert [a.id for a in await client.list_approvals()] == [second.id]
            [dropped] = reply_texts(await client.get_thread(first.thread_id))
            assert "dropped" in dropped
            await noticed(second)

            # denied: the Run ends without starting
            await client.answer_approval(second.id, "deny")
            denied = reply_texts(await client.get_thread(second.thread_id))
            assert denied == ["This run was denied, so it never started."]

            # firing 3, approved: the Run runs
            await client.advance_clock(3600)
            third = await eventually(
                lambda: new_approval(client, {first.thread_id, second.thread_id}), within=30
            )
            await noticed(third)
            await client.answer_approval(third.id, "once")
            await eventually(
                lambda: _answered(client, third.thread_id, "There are 2 open issues."),
                what="the approved Run",
            )
            collecting.cancel()
        await client.cancel_task(task.id)
        assert not await client.list_approvals()
    assert (stack.workspace / "gh-calls.log").read_text().splitlines() == [f"gh {ISSUES[3:]}"]


async def test_4_the_tui_inbox_answers_run_approvals(stack: Stack) -> None:
    await clear_of_the_hour()
    stack.write_permissions(f"- tool: bash\n  pattern: {ISSUES}\n")
    stack.write_script(_issues_script())

    async with stack.client() as client:
        chat = await client.send("Go read the GitHub open issues, every hour, ask for approval")
        assert chat.error is None
        [task] = await client.list_tasks()
        app = PukumahiApp(stack.url, reconnect_delay=0.2)
        async with app.run_test(size=(110, 32), notifications=True) as pilot:
            await eventually_now(lambda: app.inbox.threads is not None, within=15)

            async def open_from_inbox(thread_id: str) -> None:
                await eventually_now(
                    lambda: any(r.thread_id == thread_id for r in app.inbox.rows),
                    within=15,
                    what="the Inbox row",
                )
                app.inbox.threads.focus()
                ids = [r.thread_id for r in app.inbox.rows]
                shift = ids.index(thread_id) - ids.index(app.inbox.selected_thread_id or ids[0])
                await pilot.press(*["down" if shift > 0 else "up"] * abs(shift))
                assert app.inbox.selected_thread_id == thread_id
                await pilot.press("enter")
                await eventually_now(
                    lambda: len(app.screen.query(ApprovalPrompt)) == 1, within=15, what="the prompt"
                )
                assert isinstance(app.focused, ApprovalPrompt)

            # approved with y: the Run runs
            await client.advance_clock(3600)
            first = await eventually(lambda: new_approval(client, set()), within=30)
            await open_from_inbox(first.thread_id)
            await pilot.press("y")
            await eventually(
                lambda: _answered(client, first.thread_id, "There are 2 open issues."),
                what="the approved Run",
            )
            await eventually_now(lambda: not app.screen.query(ApprovalPrompt), within=15)
            await pilot.press("escape")

            # denied with n: the Run ends without starting
            await client.advance_clock(3600)
            second = await eventually(lambda: new_approval(client, {first.thread_id}), within=30)
            await open_from_inbox(second.thread_id)
            await pilot.press("n")
            await eventually(
                lambda: _answered(
                    client, second.thread_id, "This run was denied, so it never started."
                ),
                what="the denial note",
            )
            await eventually_now(lambda: not app.screen.query(ApprovalPrompt), within=15)
            assert reply_texts(await client.get_thread(second.thread_id)) == [
                "This run was denied, so it never started."
            ]
        await client.cancel_task(task.id)
        assert not await client.list_approvals()
    # only the approved Run called the model's tool; the denied one never started
    assert (stack.workspace / "gh-calls.log").read_text().splitlines() == [f"gh {ISSUES[3:]}"]


def _issues_script() -> list[dict[str, object]]:
    return [
        {
            "user": "every hour",
            "after": 0,
            "call": {
                "name": "create_schedule",
                "arguments": {"cron": "0 * * * *", "prompt": ISSUES_PROMPT, "ask_before_run": True},
            },
        },
        {"user": "every hour", "after": 1, "reply": "Created: {result}"},
        {
            "user": "report how many are open",
            "after": 0,
            "call": {"name": "bash", "arguments": {"command": ISSUES}},
        },
        {"user": "report how many are open", "after": 1, "reply": "There are 2 open issues."},
    ]


# -- 5 ---------------------------------------------------------------------------------------


async def test_5_gh_asks_once_and_always_allow_stops_the_asking(stack: Stack) -> None:
    # the image ships the real gh; the runs below use the stand-in mounted over it
    assert stack.exec("/usr/bin/gh", "--version").startswith("gh version")
    shipped = yaml.safe_load((stack.config / "permissions.yaml").read_text())
    assert not any(rule["pattern"].startswith("gh") for rule in shipped)  # the baseline asks
    command = "gh issue list --repo tucktuck101/pukumahi"
    stack.write_script(
        [
            {
                "user": "open issues",
                "after": 0,
                "call": {"name": "bash", "arguments": {"command": command}},
            },
            {"user": "open issues", "after": 1, "reply": "Open issues:\n{result}"},
        ]
    )

    first = stack.cli("send", "list the open issues", stdin="a\n")  # "always allow"

    assert command in first.stderr  # it asked, naming the command
    assert "Second sample issue" in first.stdout  # and ran it once allowed
    assert yaml.safe_load((stack.config / "permissions.yaml").read_text()) == [
        *shipped,
        {"tool": "bash", "pattern": command},
    ]

    # Nobody is there to answer this time (end of input would deny): it must not ask.
    second = stack.cli("send", "list the open issues again", stdin="")

    assert command not in second.stderr
    assert "Second sample issue" in second.stdout
    calls = (stack.workspace / "gh-calls.log").read_text().splitlines()
    assert calls == [f"gh {command[3:]}"] * 2
    async with stack.client() as client:
        assert await client.list_approvals() == []
    assert FAKE_TOKEN not in first.stdout  # the token reached gh, not the conversation


# -- 6 ---------------------------------------------------------------------------------------


async def test_6_a_timer_and_a_folder_watch_each_produce_a_run_thread(stack: Stack) -> None:
    (stack.workspace / "dropbox").mkdir()
    stack.write_script(
        [
            {
                "user": "remind me",
                "after": 0,
                "call": {
                    "name": "create_timer",
                    "arguments": {"prompt": "Drink some water", "in_seconds": 3},
                },
            },
            {
                "user": "watch the dropbox",
                "after": 0,
                "call": {
                    "name": "create_watch",
                    "arguments": {
                        "prompt": "Say what arrived",
                        "interval_seconds": 2,
                        "folder": "dropbox",
                    },
                },
            },
            {"user": "(remind me|watch the dropbox)", "after": 1, "reply": "Created."},
            {"user": "Drink some water", "reply": "Time for water."},
            {"user": "Say what arrived", "reply": "A file arrived: {result}"},
        ]
    )

    async with stack.client() as client:
        chat = await client.send("remind me shortly")
        assert chat.error is None
        timer_thread = await eventually(
            lambda: inbox_thread(client, "Time for water."), what="the Timer's Run"
        )
        assert timer_thread.thread.id != chat.thread_id
        timer_view = await client.get_thread(timer_thread.thread.id)
        assert timer_view.messages[0].message == UserMessage("Drink some water")

        async with client.send_and_stream("watch the dropbox folder every 2 seconds") as reply:
            # the model's interval is the person's to confirm: nothing is polled until then
            approval = await eventually(lambda: new_approval(client, set()), what="the Approval")
            assert approval.subject["summary"] == "Watch folder dropbox every 2s"
            assert await client.list_tasks() == []
            await client.answer_approval(approval.id, "once")
            assert (await reply.result()).error is None
        await asyncio.sleep(5)  # past the first check, which only records the folder
        assert await inbox_thread(client, "A file arrived") is None  # nothing changed, no Run
        (stack.workspace / "dropbox" / "report.txt").write_text("quarterly numbers")

        run = await eventually(lambda: inbox_thread(client, "A file arrived"), what="Watch Run")
        view = await client.get_thread(run.thread.id)
        first = view.messages[0].message
        assert isinstance(first, UserMessage)
        assert first.text.startswith("Say what arrived")
        assert "report.txt" in first.text  # the Run is told what changed


# -- 7 ---------------------------------------------------------------------------------------


async def test_7_remember_stores_a_fact_a_new_thread_uses(stack: Stack) -> None:
    stack.write_script(
        [
            {
                "user": "favourite colour",
                "system": "favourite colour is teal",
                "reply": "Your favourite colour is teal.",
            },
            {"user": "favourite colour", "reply": "I do not know."},
        ]
    )

    before = stack.cli("send", "what is my favourite colour?")
    assert before.stdout.strip() == "I do not know."

    remembered = stack.cli("send", "/remember my favourite colour is teal")
    assert remembered.returncode == 0
    assert "teal" in (stack.memory / "index.md").read_text()  # a plain file on the Mac

    after = stack.cli("send", "what is my favourite colour?")  # a new Thread
    assert after.stdout.strip() == "Your favourite colour is teal."
    assert after.stderr != before.stderr  # not the same Thread


# -- 8 ---------------------------------------------------------------------------------------


async def test_8_restarting_the_agent_mid_run_resumes_it_with_a_notification(
    stack: Stack,
) -> None:
    await _interrupted_run_resumes(stack, stack.restart)


async def test_8_an_agent_killed_mid_run_resumes_it_too(stack: Stack) -> None:
    await _interrupted_run_resumes(stack, stack.kill)


async def _interrupted_run_resumes(stack: Stack, interrupt: Callable[[], None]) -> None:
    stack.write_permissions("- tool: bash\n  pattern: sleep 20\n")
    stack.write_script(
        [
            {
                "user": "slow thing",
                "after": 0,
                "call": {"name": "bash", "arguments": {"command": "sleep 20"}},
            },
            {"user": "slow thing", "after": 1, "reply": "The slow thing is done."},
        ]
    )
    async with stack.client() as client:
        thread_id = (await client.send_message("do the slow thing")).thread_id
        await eventually_now(
            lambda: stack.exec("sh", "-c", "grep -l '^sleep$' /proc/[0-9]*/comm || true").strip(),
            what="the command to be running",
        )

        await asyncio.to_thread(interrupt)

        async with client.events(replay=True) as events:
            resumed = await _next_event(events, lambda e: e.type == "message.out")
        assert (resumed.thread_id, resumed.data["kind"]) == (thread_id, "resumed")
        await eventually(
            lambda: _answered(client, thread_id, "The slow thing is done."),
            what="the Run to finish",
        )


async def _next_event(events: AsyncIterator[Event], wanted: Callable[[Event], bool]) -> Event:
    async def find() -> Event:
        async for event in events:
            if wanted(event):
                return event
        raise AssertionError("event stream ended")

    return await asyncio.wait_for(find(), 30)


async def test_8_work_that_fails_three_times_lands_as_a_failed_thread(stack: Stack) -> None:
    stack.write_script([{"user": "doomed", "fail": "model unavailable"}])

    async with stack.client() as client:
        thread_id, waits, failed = await send_until_failed(client, "this is doomed")
        assert waits == [10, 60]  # the Agent's real retry waits, fast-forwarded
        assert (failed.thread_id, failed.data["attempts"]) == (thread_id, 3)
        summary = next(s for s in await client.list_threads() if s.thread.id == thread_id)
        assert summary.thread.failed
        assert summary.unread

        # fixed upstream: /retry runs the same message again
        stack.write_script([{"user": "doomed", "reply": "Recovered."}])
        retried = stack.cli("send", "/retry", "--thread", thread_id)
        assert retried.returncode == 0
        await eventually(lambda: _answered(client, thread_id, "Recovered."), what="the retry")
        assert not (await client.get_thread(thread_id)).thread.failed
