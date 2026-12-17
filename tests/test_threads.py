"""Ticket #13: the person archives and deletes Threads (client API, plain language, `send`)."""

import asyncio

import pytest

from pukumahi.client import AgentError, NotFound
from pukumahi.harness.events import REPLY_DONE, THREAD_ARCHIVED, THREAD_DELETED
from pukumahi.harness.messages import ToolCall, ToolResultMessage
from pukumahi.harness.providers.fake import CallTool, Reply
from pukumahi.harness.tools import Block, Decision, Tool
from tests.support import AgentHarness, take


async def thread_with(harness: AgentHarness, question: str, reply: str = "ok") -> str:
    harness.provider.add(reply)
    return (await harness.client.send(question)).thread_id


async def inbox_ids(harness: AgentHarness) -> list[str]:
    return [s.thread.id for s in await harness.client.list_threads()]


async def tool_results(harness: AgentHarness, thread_id: str) -> list[ToolResultMessage]:
    view = await harness.client.get_thread(thread_id)
    return [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]


# Client API


async def test_archiving_hides_the_thread_from_the_inbox_but_keeps_it(
    harness: AgentHarness,
) -> None:
    keep = await thread_with(harness, "keep me")
    archived = await thread_with(harness, "archive me")

    await harness.client.archive_thread(archived)

    assert await inbox_ids(harness) == [keep]
    view = await harness.client.get_thread(archived)  # still readable by its ID
    assert len(view.messages) == 2


async def test_archiving_twice_is_fine_and_an_unknown_thread_is_refused(
    harness: AgentHarness,
) -> None:
    thread = await thread_with(harness, "hi")

    await harness.client.archive_thread(thread)
    await harness.client.archive_thread(thread)

    assert await inbox_ids(harness) == []
    with pytest.raises(NotFound, match="no such thread: nope"):
        await harness.client.archive_thread("nope")


async def test_writing_in_an_archived_thread_brings_it_back_to_the_inbox(
    harness: AgentHarness,
) -> None:
    thread = await thread_with(harness, "hi")
    await harness.client.archive_thread(thread)

    harness.provider.add("welcome back")
    await harness.client.send("are you there?", thread)

    assert await inbox_ids(harness) == [thread]


async def test_an_archived_thread_stays_archived_across_a_restart(harness: AgentHarness) -> None:
    thread = await thread_with(harness, "hi")
    await harness.client.archive_thread(thread)

    await harness.restart()

    assert await inbox_ids(harness) == []
    assert (await harness.client.get_thread(thread)).thread.id == thread


async def test_deleting_removes_the_thread_and_what_was_waiting_in_it(
    harness: AgentHarness,
) -> None:
    keep = await thread_with(harness, "keep me")
    doomed = await thread_with(harness, "delete me")  # leaves an undelivered Message out

    await harness.client.delete_thread(doomed)

    assert await inbox_ids(harness) == [keep]
    with pytest.raises(NotFound):
        await harness.client.get_thread(doomed)
    assert {out.thread_id for out in await harness.agent.outbox.undelivered()} == {keep}
    with pytest.raises(NotFound):
        await harness.client.delete_thread(doomed)
    harness.provider.add("fresh")
    with pytest.raises(AgentError, match="no such thread"):
        await harness.client.send("hello?", doomed)  # and it cannot be written to


async def test_archiving_and_deleting_are_announced_to_every_client(
    harness: AgentHarness,
) -> None:
    first = await thread_with(harness, "one")
    second = await thread_with(harness, "two")
    async with harness.connect().events() as events:
        await harness.client.archive_thread(first)
        await harness.client.delete_thread(second)

        archived, deleted = await take(events, 2, types={THREAD_ARCHIVED, THREAD_DELETED})

    assert (archived.type, archived.thread_id) == (THREAD_ARCHIVED, first)
    assert (deleted.type, deleted.thread_id) == (THREAD_DELETED, second)


async def test_deleting_a_thread_while_the_agent_is_answering_it_drops_the_reply(
    harness: AgentHarness,
) -> None:
    thread = await thread_with(harness, "first")
    release = asyncio.Event()
    harness.provider.add(Reply("too late", gate=release), "answer to the next thread")

    async with harness.client.send_and_stream("second", thread) as reply:
        await harness.client.delete_thread(thread)
        release.set()
        finished = [e async for e in reply if e.type == REPLY_DONE]

    assert [e.data["message_id"] for e in finished] == [None]  # ended without a reply
    assert (await harness.client.send("still working?")).text == "answer to the next thread"
    assert thread not in {out.thread_id for out in await harness.agent.outbox.undelivered()}


# Plain language: the model uses the Thread Tools


async def test_the_model_is_told_which_thread_it_is_in(harness: AgentHarness) -> None:
    thread = await thread_with(harness, "hi")

    assert f"Thread `{thread}`" in harness.provider.calls[0][1].system_prompt


async def test_archive_this_thread_in_plain_language(harness: AgentHarness) -> None:
    thread = await thread_with(harness, "hi")
    harness.provider.add(CallTool("archive_thread", {"thread_id": thread}), "Archived it.")

    reply = await harness.client.send("please archive this thread", thread)

    assert (reply.text, reply.error) == ("Archived it.", None)
    assert await inbox_ids(harness) == []
    assert [r.text for r in await tool_results(harness, thread)] == [f"Archived thread {thread}."]


async def test_delete_another_thread_in_plain_language(harness: AgentHarness) -> None:
    keep = await thread_with(harness, "keep me")
    doomed = await thread_with(harness, "old stuff")
    harness.provider.add(
        CallTool("list_threads", {}), CallTool("delete_thread", {"thread_id": doomed}), "Gone."
    )

    reply = await harness.client.send("delete my old stuff thread", keep)

    assert reply.error is None
    [listed, deleted] = await tool_results(harness, keep)
    assert doomed in listed.text and keep in listed.text
    assert deleted.text == f"Deleted thread {doomed}."
    assert await inbox_ids(harness) == [keep]


async def test_delete_this_thread_in_plain_language_ends_cleanly(harness: AgentHarness) -> None:
    thread = await thread_with(harness, "hi")
    harness.provider.add(CallTool("delete_thread", {"thread_id": thread}, text="Deleting it."))

    reply = await harness.client.send("delete this thread", thread)

    assert (reply.text.strip(), reply.error) == ("Deleting it.", None)
    assert await inbox_ids(harness) == []
    with pytest.raises(NotFound):
        await harness.client.get_thread(thread)


async def test_the_thread_tools_report_problems_to_the_model(harness: AgentHarness) -> None:
    thread = await thread_with(harness, "hi")
    harness.provider.add(
        CallTool("archive_thread", {"thread_id": "nope"}),
        CallTool("delete_thread", {}),
        "I could not.",
    )

    await harness.client.send("archive nope", thread)

    [archive, delete] = await tool_results(harness, thread)
    assert (archive.is_error, archive.text) == (True, "no such thread: nope")
    assert (delete.is_error, delete.text) == (
        True,
        "missing or invalid argument: thread_id must be a string",
    )


async def test_deleting_a_thread_asks_the_permission_gate_but_archiving_does_not(
    harness: AgentHarness,
) -> None:
    asked: list[str] = []

    async def gate(item: object, call: ToolCall, tool: Tool) -> Decision:
        asked.append(call.name)
        return Block("not allowed")

    harness.agent.gate = gate
    thread = await thread_with(harness, "hi")
    harness.provider.add(
        CallTool("list_threads", {}),
        CallTool("archive_thread", {"thread_id": thread}),
        CallTool("delete_thread", {"thread_id": thread}),
        "done",
    )

    await harness.client.send("tidy up", thread)

    assert asked == ["delete_thread"]
    assert (await harness.client.get_thread(thread)).thread.id == thread  # blocked: still there
    assert await inbox_ids(harness) == []  # archived


# Slash commands in `pukumahi send`


async def test_archive_and_delete_slash_commands_act_on_the_thread_given(
    harness: AgentHarness,
) -> None:
    kept = await thread_with(harness, "kept")
    archived = await thread_with(harness, "archived")
    deleted = await thread_with(harness, "deleted")
    calls = len(harness.provider.calls)

    one = await harness.cli("send", "/archive", "--thread", archived)
    two = await harness.cli("send", "/delete", "--thread", deleted)

    assert (one.code, one.stdout, one.stderr) == (0, f"Archived thread {archived}.\n", "")
    assert (two.code, two.stdout, two.stderr) == (0, f"Deleted thread {deleted}.\n", "")
    assert await inbox_ids(harness) == [kept]
    assert len(harness.provider.calls) == calls  # no model call


async def test_thread_slash_commands_report_problems(harness: AgentHarness) -> None:
    unknown = await harness.cli("send", "/archive", "--thread", "nope")
    no_thread = await harness.cli("send", "/delete")
    new = await harness.cli("send", "/new")
    extra = await harness.cli("send", "/archive now")
    missing = await harness.cli("send", "/open")

    assert (unknown.code, unknown.stderr) == (1, "error: no such thread: nope\n")
    assert (no_thread.code, no_thread.stderr) == (
        2,
        "error: /delete needs a Thread: pass --thread <id>\n",
    )
    assert new.code == 2
    assert "pukumahi send" in new.stderr
    assert (extra.code, extra.stderr) == (2, "error: usage: /archive\n")
    assert (missing.code, missing.stderr) == (2, "error: usage: /open <thread>\n")
    assert harness.provider.calls == []


async def test_open_slash_command_prints_the_thread(harness: AgentHarness) -> None:
    thread = await thread_with(harness, "what is 2+2?", "It is 4.")
    harness.provider.add(CallTool("list_threads", {}), "Just the one.")
    await harness.client.send("what do I have?", thread)

    opened = await harness.cli("send", f"/open {thread}")
    missing = await harness.cli("send", "/open nope")

    assert (opened.code, opened.stderr) == (0, "")
    assert opened.stdout == (
        f"thread: {thread}\nyou: what is 2+2?\nIt is 4.\nyou: what do I have?\n"
        "[tool] list_threads\nJust the one.\n"
    )
    assert (missing.code, missing.stderr) == (1, "error: no such thread: nope\n")


async def test_help_slash_command_lists_every_command(harness: AgentHarness) -> None:
    result = await harness.cli("send", "/help")

    assert result.code == 0
    for usage in ("/new", "/open <thread>", "/archive", "/delete", "/help", "/remember <fact>"):
        assert any(line.startswith(usage + " ") for line in result.stdout.splitlines()), usage
    assert harness.provider.calls == []
