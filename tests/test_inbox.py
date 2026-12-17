"""Ticket #6: the Inbox through the client API: order by latest activity, unread, mark read."""

from datetime import timedelta

import pytest

from pukumahi.client import AgentError
from pukumahi.data.storage import ThreadSummary
from pukumahi.harness.messages import AssistantMessage, UserMessage
from tests.support import AgentHarness


def reply_text(summary: ThreadSummary) -> str:
    message = summary.last_message.message
    assert isinstance(message, AssistantMessage)
    return message.text


async def test_empty_inbox(harness: AgentHarness) -> None:
    assert await harness.client.list_threads() == []


async def test_threads_are_listed_by_latest_activity(harness: AgentHarness) -> None:
    harness.provider.add("r1", "r2", "r3")
    first = await harness.client.send("first")
    await harness.clock.advance(60)
    second = await harness.client.send("second")
    await harness.clock.advance(60)
    assert [s.thread.id for s in await harness.client.list_threads()] == [
        second.thread_id,
        first.thread_id,
    ]

    await harness.client.send("more on the first", first.thread_id)  # newest activity now

    inbox = await harness.client.list_threads()
    assert [s.thread.id for s in inbox] == [first.thread_id, second.thread_id]
    assert [reply_text(s) for s in inbox] == ["r3", "r2"]


async def test_threads_with_equal_activity_time_list_the_later_message_first(
    harness: AgentHarness,
) -> None:
    harness.provider.add("r1", "r2")  # the ManualClock does not move
    first = await harness.client.send("a")
    second = await harness.client.send("b")

    inbox = await harness.client.list_threads()

    assert [s.thread.id for s in inbox] == [second.thread_id, first.thread_id]


async def test_a_reply_makes_the_thread_unread_until_it_is_marked_read(
    harness: AgentHarness,
) -> None:
    harness.provider.add("r1", "r2")
    first = await harness.client.send("a")
    second = await harness.client.send("b")
    assert {s.thread.id: s.unread for s in await harness.client.list_threads()} == {
        first.thread_id: True,
        second.thread_id: True,
    }

    await harness.client.mark_read(first.thread_id)

    assert {s.thread.id: s.unread for s in await harness.client.list_threads()} == {
        first.thread_id: False,
        second.thread_id: True,
    }


async def test_the_persons_own_message_does_not_make_a_thread_unread(
    harness: AgentHarness,
) -> None:
    harness.provider.add("r1")
    sent = await harness.client.send("a")
    await harness.client.mark_read(sent.thread_id)

    await harness.client.send_message("and one more, unanswered yet", sent.thread_id)

    [summary] = await harness.client.list_threads()
    assert summary.unread is False
    assert summary.last_message.message == UserMessage("and one more, unanswered yet")


async def test_a_new_reply_makes_a_read_thread_unread_again(harness: AgentHarness) -> None:
    harness.provider.add("r1", "r2")
    sent = await harness.client.send("a")
    await harness.client.mark_read(sent.thread_id)

    await harness.client.send("b", sent.thread_id)

    [summary] = await harness.client.list_threads()
    assert summary.unread is True


async def test_unread_and_order_survive_a_restart(harness: AgentHarness) -> None:
    harness.provider.add("r1", "r2")
    first = await harness.client.send("a")
    await harness.clock.advance(1)
    second = await harness.client.send("b")
    await harness.client.mark_read(second.thread_id)

    await harness.restart()

    inbox = await harness.client.list_threads()
    assert [(s.thread.id, s.unread) for s in inbox] == [
        (second.thread_id, False),
        (first.thread_id, True),
    ]
    assert inbox[0].thread.updated_at - inbox[1].thread.updated_at == timedelta(seconds=1)


async def test_marking_an_unknown_thread_read_is_an_error(harness: AgentHarness) -> None:
    with pytest.raises(AgentError, match="no such thread"):
        await harness.client.mark_read("nope")
