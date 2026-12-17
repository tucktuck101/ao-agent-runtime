"""Ticket #6: Messages out: production order, delivery acknowledgement, replay on connect.

Driven through the client API, the way any CLI would use it.
"""

from pukumahi.harness.events import MESSAGE_OUT
from pukumahi.harness.messages import AssistantMessage
from tests.support import AgentHarness, take


async def test_replies_are_messages_out_in_production_order(harness: AgentHarness) -> None:
    harness.provider.add("one", "two", "three")
    first = await harness.client.send("a")
    second = await harness.client.send("b")
    # a later reply in the first Thread, produced after the second Thread's
    third = await harness.client.send("c", first.thread_id)

    async with harness.client.events(replay=True) as events:
        out = await take(events, 3)

    assert [e.type for e in out] == [MESSAGE_OUT] * 3
    assert [e.thread_id for e in out] == [first.thread_id, second.thread_id, third.thread_id]
    assert [e.data["id"] for e in out] == sorted(e.data["id"] for e in out)
    view = await harness.client.get_thread(first.thread_id)
    stored = {m.id: m.message for m in view.messages}
    reply = stored[out[2].data["message_id"]]
    assert isinstance(reply, AssistantMessage)
    assert reply.text == "three"


async def test_messages_stay_undelivered_until_a_cli_acknowledges(harness: AgentHarness) -> None:
    harness.provider.add("one", "two")
    await harness.client.send("a")
    await harness.client.send("b")

    async with harness.client.events(replay=True) as events:
        seen = await take(events, 2)
    async with harness.client.events(replay=True) as events:  # nobody acknowledged
        again = await take(events, 2)
    assert [e.data["id"] for e in again] == [e.data["id"] for e in seen]

    await harness.client.ack([seen[0].data["id"]])
    async with harness.client.events(replay=True) as events:
        remaining = await take(events, 1)
    assert [e.data["id"] for e in remaining] == [seen[1].data["id"]]

    await harness.client.ack([seen[1].data["id"], seen[0].data["id"]])  # repeating is harmless
    async with harness.client.events(replay=True) as events:
        harness.provider.add("three")
        await harness.client.send("c")
        [live] = await take(events, 1, types={MESSAGE_OUT})
    assert live.data["id"] > seen[1].data["id"]  # only the new one, nothing replayed


async def test_undelivered_messages_replay_after_an_agent_restart(harness: AgentHarness) -> None:
    harness.provider.add("one")
    sent = await harness.client.send("a")

    await harness.restart()

    async with harness.client.events(replay=True) as events:
        [replayed] = await take(events, 1)
    assert replayed.thread_id == sent.thread_id


async def test_live_messages_follow_the_replay_without_duplicates(harness: AgentHarness) -> None:
    harness.provider.add("old", "new")
    await harness.client.send("a")

    async with harness.client.events(replay=True) as events:
        await harness.client.send("b")
        out = await take(events, 2, types={MESSAGE_OUT})

    assert out[0].data["id"] < out[1].data["id"]


async def test_two_clis_receive_the_same_messages_and_either_acknowledgement_delivers(
    harness: AgentHarness,
) -> None:
    harness.provider.add("hello")
    second = harness.connect()

    async with harness.client.events() as mine, second.events() as theirs:
        sent = await harness.client.send("hi")
        [a] = await take(mine, 1, types={MESSAGE_OUT})
        [b] = await take(theirs, 1, types={MESSAGE_OUT})
        assert (a.data, a.thread_id) == (b.data, sent.thread_id)
        await second.ack([b.data["id"]])

    async with harness.client.events(replay=True) as events:
        harness.provider.add("after")
        await harness.client.send("again")
        [next_out] = await take(events, 1, types={MESSAGE_OUT})
    assert next_out.data["id"] > a.data["id"]
