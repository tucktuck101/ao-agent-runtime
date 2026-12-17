"""Ticket #3: send a message, get a reply: through the client API and the CLI."""

import asyncio

import pytest

from pukumahi.client import AgentError
from pukumahi.harness.messages import AssistantMessage, UserMessage
from pukumahi.harness.provider import Context
from pukumahi.harness.providers.fake import Fail, Reply
from tests.support import AgentHarness, configured_prompt


def count_user_messages(context: Context) -> str:
    return f"I have seen {sum(isinstance(m, UserMessage) for m in context.messages)} messages"


async def test_reply_streams_in_pieces_and_is_kept_in_the_thread(harness: AgentHarness) -> None:
    harness.provider.add("Hello there, operator")

    async with harness.client.send_and_stream("hi") as reply:
        deltas = [e.data["text"] async for e in reply if e.type == "reply.delta"]
    thread = await harness.client.get_thread(reply.sent.thread_id)

    assert deltas == ["Hello ", "there, ", "operator"]
    assert thread.messages[0].message == UserMessage("hi")
    assert isinstance(thread.messages[1].message, AssistantMessage)
    assert thread.messages[1].message.text == "Hello there, operator"


async def test_model_is_called_with_the_configured_prompt_and_model(
    harness: AgentHarness,
) -> None:
    harness.provider.add("ok")
    await harness.client.send("hi")

    [(model, context)] = harness.provider.calls
    assert model == "m1"
    assert configured_prompt(context.system_prompt) == "You are a test agent."


async def test_second_send_to_the_same_thread_sees_earlier_messages(
    harness: AgentHarness,
) -> None:
    harness.provider.add(count_user_messages, count_user_messages)

    first = await harness.client.send("one")
    second = await harness.client.send("two", first.thread_id)

    assert first.text == "I have seen 1 messages"
    assert second.thread_id == first.thread_id
    assert second.text == "I have seen 2 messages"


async def test_a_new_thread_does_not_see_other_threads(harness: AgentHarness) -> None:
    harness.provider.add(count_user_messages, count_user_messages)

    first = await harness.client.send("one")
    other = await harness.client.send("two")

    assert other.thread_id != first.thread_id
    assert other.text == "I have seen 1 messages"


async def test_thread_survives_stopping_and_starting_the_agent(harness: AgentHarness) -> None:
    harness.provider.add(count_user_messages, count_user_messages)
    first = await harness.client.send("one")

    await harness.restart()

    thread = await harness.client.get_thread(first.thread_id)
    assert [type(m.message).__name__ for m in thread.messages] == [
        "UserMessage",
        "AssistantMessage",
    ]
    second = await harness.client.send("two", first.thread_id)
    assert second.text == "I have seen 2 messages"


async def test_unknown_thread_is_rejected(harness: AgentHarness) -> None:
    with pytest.raises(AgentError, match="no such thread: nope"):
        await harness.client.send_message("hi", "nope")
    with pytest.raises(AgentError, match="no such thread: nope"):
        await harness.client.get_thread("nope")


async def test_a_failing_model_call_is_reported_and_the_agent_carries_on(
    harness: AgentHarness,
) -> None:
    harness.provider.add(Fail("rate limited"), Fail("rate limited"), Fail("rate limited"))
    harness.provider.add("back again")

    failed = await harness.elapsing(harness.client.send("hi"))
    ok = await harness.client.send("hello?")

    assert failed.error == "rate limited"
    assert ok.error is None
    assert ok.text == "back again"


async def test_cli_send_streams_the_reply_and_names_the_thread(harness: AgentHarness) -> None:
    harness.provider.add("Hello from the Agent")

    result = await harness.cli("send", "hi")

    assert result.code == 0
    assert result.stdout == "Hello from the Agent\n"
    thread_id = result.stderr.removeprefix("thread: ").strip()
    thread = await harness.client.get_thread(thread_id)
    assert thread.messages[0].message == UserMessage("hi")


async def test_cli_send_to_an_existing_thread_continues_it(harness: AgentHarness) -> None:
    harness.provider.add(count_user_messages, count_user_messages)

    first = await harness.cli("send", "one")
    thread_id = first.stderr.removeprefix("thread: ").strip()
    second = await harness.cli("send", "--thread", thread_id, "two")

    assert second.stdout == "I have seen 2 messages\n"


async def test_cli_send_no_wait_returns_the_thread_id_before_the_reply(
    harness: AgentHarness,
) -> None:
    release = asyncio.Event()
    harness.provider.add(Reply("late reply", gate=release), "second reply")

    result = await harness.cli("send", "--no-wait", "hi")

    thread_id = result.stdout.strip()
    assert result.code == 0
    assert result.stderr == ""
    assert [m.message for m in (await harness.client.get_thread(thread_id)).messages] == [
        UserMessage("hi")
    ]

    release.set()
    await harness.client.send("again", thread_id)  # queued behind the first reply
    thread = await harness.client.get_thread(thread_id)
    assert [m.message.text for m in thread.messages if isinstance(m.message, AssistantMessage)] == [
        "late reply",
        "second reply",
    ]


async def test_cli_send_reports_a_failed_reply(harness: AgentHarness) -> None:
    harness.provider.add(Fail("rate limited"), Fail("rate limited"), Fail("rate limited"))

    result = await harness.elapsing(harness.cli("send", "hi"))

    assert result.code == 1
    assert "error: rate limited" in result.stderr


async def test_cli_send_reports_an_unreachable_agent(harness: AgentHarness) -> None:
    from pukumahi import cli

    code = await asyncio.to_thread(cli.main, ["--url", "http://127.0.0.1:1", "send", "hi"])

    assert code == 1
