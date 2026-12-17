"""Ticket #13 in the full-screen CLI: Slash commands typed in the Inbox and in a Thread."""

from textual.widgets import Input, Static

from pukumahi.harness.messages import UserMessage
from tests.support import AgentHarness, eventually
from tests.test_tui import (
    inbox_shows,
    open_cli,
    reply_texts,
    thread_screen,
    toasts,
)


def title(app_screen_title: Static) -> str:
    return str(app_screen_title.content)


async def make_thread(harness: AgentHarness, question: str, reply: str = "ok") -> str:
    harness.provider.add(reply)
    return (await harness.client.send(question)).thread_id


async def inbox_ids(harness: AgentHarness) -> list[str]:
    return [s.thread.id for s in await harness.client.list_threads()]


def notes(screen: object) -> list[str]:
    assert hasattr(screen, "query")
    return [str(s.content) for s in screen.query(Static) if s.has_class("note")]


async def test_new_from_the_inbox_opens_a_blank_thread_that_the_first_message_starts(
    harness: AgentHarness,
) -> None:
    harness.provider.add("hello!")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 0)

        await pilot.press("/", *"new", "enter")
        await eventually(lambda: app.open_thread is not None)
        assert thread_screen(app).thread_id is None
        await pilot.press(*"hi", "enter")

        await eventually(lambda: reply_texts(app) == ["hello!"])
    assert len(await inbox_ids(harness)) == 1


async def test_new_inside_a_thread_switches_to_a_blank_thread(harness: AgentHarness) -> None:
    await make_thread(harness, "first")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 1)
        await pilot.press("enter")
        await eventually(lambda: app.open_thread is not None and app.open_thread.thread_id)
        first = thread_screen(app)

        await pilot.press(*"/new", "enter")

        await eventually(lambda: app.open_thread is not None and app.open_thread is not first)
        assert thread_screen(app).thread_id is None
        await pilot.press("escape")  # one step back: the Inbox, not the first Thread
        await eventually(lambda: app.open_thread is None)


async def test_archive_inside_a_thread_returns_to_the_inbox_without_it(
    harness: AgentHarness,
) -> None:
    keep = await make_thread(harness, "keep me")
    archived = await make_thread(harness, "archive me")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 2)
        await pilot.press("enter")  # the newest Thread: "archive me"
        await eventually(lambda: app.open_thread is not None and app.open_thread.thread_id)
        assert thread_screen(app).thread_id == archived

        await pilot.press(*"/archive", "enter")

        await eventually(lambda: app.open_thread is None)
        await inbox_shows(app, 1)
        assert await inbox_ids(harness) == [keep]
        assert toasts(app)[-1] == ("/archive", f"Archived thread {archived}.")
    assert (await harness.client.get_thread(archived)).thread.id == archived  # kept


async def test_delete_inside_a_thread_returns_to_the_inbox_without_it(
    harness: AgentHarness,
) -> None:
    keep = await make_thread(harness, "keep me")
    doomed = await make_thread(harness, "delete me")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 2)
        await pilot.press("enter")
        await eventually(lambda: app.open_thread is not None and app.open_thread.thread_id)

        await pilot.press(*"/delete", "enter")

        await eventually(lambda: app.open_thread is None)
        await inbox_shows(app, 1)
        assert ("/delete", f"Deleted thread {doomed}.") in toasts(app)
    assert await inbox_ids(harness) == [keep]


async def test_archive_and_delete_in_the_inbox_act_on_the_selected_thread(
    harness: AgentHarness,
) -> None:
    oldest = await make_thread(harness, "oldest")
    middle = await make_thread(harness, "middle")
    newest = await make_thread(harness, "newest")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 3)

        await pilot.press("down", "/", *"archive", "enter")  # selects "middle"
        await eventually(lambda: len(app.inbox.rows) == 2)
        await pilot.press("/", *"delete", "enter")  # the cursor stays on a remaining Thread

        await eventually(lambda: len(app.inbox.rows) == 1)
    remaining = await inbox_ids(harness)
    assert remaining in ([oldest], [newest])
    assert middle not in remaining
    assert len(remaining) == 1
    assert (await harness.client.get_thread(middle)).thread.id == middle  # archived, not deleted


async def test_open_goes_to_a_thread_by_id_even_when_it_is_archived(
    harness: AgentHarness,
) -> None:
    archived = await make_thread(harness, "the old question", "the old answer")
    await harness.client.archive_thread(archived)
    await make_thread(harness, "another")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 1)

        await pilot.press("/", *f"open {archived}", "enter")

        await eventually(lambda: app.open_thread is not None and app.open_thread.thread_id)
        assert thread_screen(app).thread_id == archived
        await eventually(lambda: reply_texts(app) == ["the old answer"])


async def test_open_with_an_unknown_id_shows_an_error_and_stays_put(
    harness: AgentHarness,
) -> None:
    await make_thread(harness, "hi")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 1)

        await pilot.press("/", *"open nope", "enter")

        await eventually(lambda: toasts(app) == [("Command failed", "no such thread: nope")])
        assert app.open_thread is None


async def test_help_in_a_thread_lists_the_commands_without_sending_anything(
    harness: AgentHarness,
) -> None:
    thread = await make_thread(harness, "hi")
    calls = len(harness.provider.calls)
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 1)
        await pilot.press("enter")
        await eventually(lambda: app.open_thread is not None and app.open_thread.thread_id)

        await pilot.press(*"/help", "enter")

        await eventually(lambda: len(notes(app.screen)) == 1)
        [help_text] = notes(app.screen)
        for usage in ("/new", "/open <thread>", "/archive", "/delete", "/help"):
            assert usage in help_text
        assert app.screen.query_one(Input).value == ""
    view = await harness.client.get_thread(thread)
    assert [m for m in view.messages if isinstance(m.message, UserMessage)].__len__() == 1
    assert len(harness.provider.calls) == calls


async def test_help_in_the_inbox_is_a_notification(harness: AgentHarness) -> None:
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 0)

        await pilot.press("/", *"help", "enter")

        await eventually(lambda: len(toasts(app)) == 1)
        [(heading, text)] = toasts(app)
        assert heading == "Command"
        assert "/archive" in text


async def test_a_bad_command_is_reported_and_not_sent_to_the_agent(
    harness: AgentHarness,
) -> None:
    await make_thread(harness, "hi")
    calls = len(harness.provider.calls)
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 1)
        await pilot.press("enter")
        await eventually(lambda: app.open_thread is not None and app.open_thread.thread_id)

        await pilot.press(*"/frobnicate", "enter")
        await eventually(
            lambda: toasts(app) == [("Command failed", "unknown command: /frobnicate")]
        )
        await pilot.press(*"/archive now", "enter")
        await eventually(lambda: len(toasts(app)) == 2)
        assert toasts(app)[1] == ("Command failed", "usage: /archive")
    assert len(harness.provider.calls) == calls


async def test_text_that_only_starts_with_a_slash_is_sent_as_a_message(
    harness: AgentHarness,
) -> None:
    harness.provider.add("It is a file.")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 0)
        await pilot.press("n")
        await pilot.press("/", *"etc/hosts - what is this?", "enter")

        await eventually(lambda: reply_texts(app) == ["It is a file."])


async def test_a_thread_deleted_elsewhere_leaves_the_screen_and_the_inbox(
    harness: AgentHarness,
) -> None:
    doomed = await make_thread(harness, "delete me")
    await make_thread(harness, "keep me")
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 2)
        await pilot.press("down", "enter")  # the older Thread
        await eventually(lambda: app.open_thread is not None and app.open_thread.thread_id)
        assert thread_screen(app).thread_id == doomed

        await harness.connect().delete_thread(doomed)  # another CLI

        await eventually(lambda: app.open_thread is None)
        await inbox_shows(app, 1)
        assert ("Thread deleted", "This Thread was deleted.") in toasts(app)


async def test_a_thread_archived_elsewhere_leaves_the_inbox(harness: AgentHarness) -> None:
    await make_thread(harness, "keep me")
    archived = await make_thread(harness, "archive me")
    async with open_cli(harness) as (app, _):
        await inbox_shows(app, 2)

        await harness.connect().archive_thread(archived)

        await eventually(lambda: len(app.inbox.rows) == 1)


async def test_asking_the_agent_to_delete_the_open_thread_closes_it(
    harness: AgentHarness,
) -> None:
    from pukumahi.harness.providers.fake import CallTool

    thread = await make_thread(harness, "hi")
    harness.provider.add(CallTool("delete_thread", {"thread_id": thread}, text="Deleting."))
    async with open_cli(harness) as (app, pilot):
        await inbox_shows(app, 1)
        await pilot.press("enter")
        await eventually(lambda: app.open_thread is not None and app.open_thread.thread_id)

        await pilot.press(*"please delete this thread", "enter")

        await eventually(lambda: app.open_thread is None)
        await inbox_shows(app, 0)
