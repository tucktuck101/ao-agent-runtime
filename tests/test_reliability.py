"""Ticket #12: retries, the dead letter, retrying a failed Thread, and resuming after a restart.

Driven through the client API with the scripted provider and the controllable clock. A
restart stops the Agent and starts a new one on the same SQLite file.
"""

import asyncio

import pytest

from pukumahi.client import AgentError
from pukumahi.harness.events import MESSAGE_OUT, REPLY_DONE, REPLY_FAILED, REPLY_RETRYING
from pukumahi.harness.messages import (
    AssistantMessage,
    Message,
    ToolResultMessage,
    UserMessage,
)
from pukumahi.harness.provider import Context
from pukumahi.harness.providers.fake import CallTool, Fail, Reply
from tests.support import AgentHarness, eventually, take


def three_failures(harness: AgentHarness) -> None:
    harness.provider.add(Fail("rate limited"), Fail("still limited"), Fail("quota exhausted"))


async def failed_thread(harness: AgentHarness, text: str = "hi") -> str:
    """A Thread whose work failed three times, so it is in the dead letter."""
    three_failures(harness)
    result = await harness.elapsing(harness.client.send(text))
    assert result.error == "quota exhausted"
    return result.thread_id


async def out_kinds(harness: AgentHarness, count: int) -> list[str]:
    async with harness.client.events(replay=True) as events:
        outs = await take(events, count, types={MESSAGE_OUT})
    return [e.data["kind"] for e in outs]


def last_user_text(context: Context) -> str:
    for message in reversed(context.messages):
        if isinstance(message, UserMessage):
            return message.text
    raise AssertionError("no user message")


def assistant_texts(messages: list[Message]) -> list[str]:
    return [m.text for m in messages if isinstance(m, AssistantMessage)]


# Retries


async def test_failing_work_is_retried_after_growing_waits(harness: AgentHarness) -> None:
    harness.provider.add(Fail("rate limited"), Fail("still limited"), "third time lucky")

    async with harness.client.send_and_stream("hi") as reply:
        stream = aiter(reply)
        [first] = await take(stream, 1, types={REPLY_RETRYING})
        assert first.data["error"] == "rate limited"
        assert len(harness.provider.calls) == 1

        await harness.clock.advance(first.data["retry_in"] - 1)
        await asyncio.sleep(0.05)
        assert len(harness.provider.calls) == 1  # the wait is not over yet

        await harness.clock.advance(1)
        [second] = await take(stream, 1, types={REPLY_RETRYING})
        assert second.data["error"] == "still limited"
        assert second.data["retry_in"] > first.data["retry_in"]
        assert len(harness.provider.calls) == 2

        await harness.clock.advance(second.data["retry_in"])
        [done] = await take(stream, 1, types={REPLY_DONE})

    view = await harness.client.get_thread(reply.sent.thread_id)
    assert assistant_texts([m.message for m in view.messages]) == ["third time lucky"]
    assert done.data["in_reply_to"] == reply.sent.message_id
    assert not view.thread.failed


async def test_work_waiting_to_be_retried_survives_a_restart_and_is_not_an_interruption(
    harness: AgentHarness,
) -> None:
    harness.provider.add(Fail("flaky"), "ok now")
    async with harness.client.events() as events:
        sent = await harness.client.send_message("hi")
        [retrying] = await take(events, 1, types={REPLY_RETRYING})

    await harness.restart()
    await harness.clock.advance(retrying.data["retry_in"])

    assert await out_kinds(harness, 1) == ["message"]  # nothing about an interruption
    view = await harness.client.get_thread(sent.thread_id)
    assert assistant_texts([m.message for m in view.messages]) == ["ok now"]


# Dead letter


async def test_work_that_fails_three_times_becomes_a_failed_thread_with_a_notification(
    harness: AgentHarness,
) -> None:
    three_failures(harness)

    async with harness.client.send_and_stream("hi") as reply:
        async for event in reply:
            if event.type == REPLY_RETRYING:
                await harness.clock.advance(event.data["retry_in"])
            last = event

    assert last.type == REPLY_FAILED
    assert last.data["error"] == "quota exhausted"
    assert len(harness.provider.calls) == 3
    await harness.clock.advance(100_000)
    await asyncio.sleep(0.05)
    assert len(harness.provider.calls) == 3  # it stopped retrying

    thread_id = reply.sent.thread_id
    [summary] = await harness.client.list_threads()
    assert summary.thread.id == thread_id
    assert summary.thread.failed
    assert summary.unread
    assert (await harness.client.get_thread(thread_id)).thread.failed
    async with harness.client.events(replay=True) as events:
        [note] = await take(events, 1, types={MESSAGE_OUT})
    assert note.thread_id == thread_id
    assert note.data["kind"] == "failed"
    assert note.data["error"] == "quota exhausted"


async def test_the_failed_thread_and_its_notification_survive_a_restart(
    harness: AgentHarness,
) -> None:
    thread_id = await failed_thread(harness)

    await harness.restart()

    assert (await harness.client.get_thread(thread_id)).thread.failed
    assert await out_kinds(harness, 1) == ["failed"]  # nobody acknowledged it
    await asyncio.sleep(0.05)
    assert len(harness.provider.calls) == 3  # and it is not run again


# Retrying a failed Thread


async def test_retry_runs_a_failed_thread_again(harness: AgentHarness) -> None:
    thread_id = await failed_thread(harness)
    harness.provider.add(last_user_text)

    retried = await harness.client.retry(thread_id)

    assert retried.error is None
    assert retried.text == "hi"
    view = await harness.client.get_thread(thread_id)
    assert not view.thread.failed
    assert [m.message for m in view.messages if isinstance(m.message, UserMessage)] == [
        UserMessage("hi")
    ]  # the message is answered again, not repeated
    assert assistant_texts([m.message for m in view.messages]) == ["hi"]
    [summary] = await harness.client.list_threads()
    assert not summary.thread.failed


async def test_a_retry_that_fails_again_goes_back_to_the_dead_letter(
    harness: AgentHarness,
) -> None:
    thread_id = await failed_thread(harness)
    three_failures(harness)

    retried = await harness.elapsing(harness.client.retry(thread_id))

    assert retried.error == "quota exhausted"
    assert (await harness.client.get_thread(thread_id)).thread.failed


async def test_retry_is_refused_for_a_thread_that_has_not_failed(harness: AgentHarness) -> None:
    harness.provider.add("fine")
    ok = await harness.client.send("hi")

    with pytest.raises(AgentError, match="has not failed"):
        await harness.client.retry(ok.thread_id)
    with pytest.raises(AgentError, match="no such thread: nope"):
        await harness.client.retry("nope")


async def test_slash_retry_in_the_cli_runs_the_failed_thread_again(harness: AgentHarness) -> None:
    thread_id = await failed_thread(harness)
    harness.provider.add("all fixed")

    result = await harness.cli("send", f"/retry {thread_id}")

    assert result.code == 0
    assert result.stdout == f"Thread {thread_id} is queued to run again.\n"

    async def answered() -> bool:
        view = await harness.client.get_thread(thread_id)
        return assistant_texts([m.message for m in view.messages]) == ["all fixed"]

    await eventually(answered)
    assert not (await harness.client.get_thread(thread_id)).thread.failed


async def test_slash_retry_needs_a_thread(harness: AgentHarness) -> None:
    result = await harness.cli("send", "/retry")

    assert result.code == 2
    assert "/retry needs a Thread" in result.stderr


async def test_slash_retry_of_a_thread_that_has_not_failed_is_refused(
    harness: AgentHarness,
) -> None:
    harness.provider.add("fine")
    ok = await harness.client.send("hi")

    result = await harness.cli("send", f"/retry {ok.thread_id}")

    assert result.code == 1
    assert "has not failed" in result.stderr


async def test_asking_the_agent_in_plain_language_retries_the_failed_thread(
    harness: AgentHarness,
) -> None:
    thread_id = await failed_thread(harness)
    harness.provider.add(
        CallTool("retry_thread", {"thread_id": thread_id}),
        "I queued it again.",
        "all fixed",
    )

    asked = await harness.client.send("please retry the thread that failed")

    async def answered() -> bool:
        view = await harness.client.get_thread(thread_id)
        return assistant_texts([m.message for m in view.messages]) == ["all fixed"]

    await eventually(answered)

    assert asked.text == "I queued it again."
    assert not (await harness.client.get_thread(thread_id)).thread.failed


# Restarts


async def test_an_interrupted_run_resumes_after_a_restart_and_says_so(
    harness: AgentHarness,
) -> None:
    harness.provider.add(Reply("never delivered", gate=asyncio.Event()), "picked up again")
    sent = await harness.client.send_message("hi")
    await eventually(lambda: len(harness.provider.calls) == 1)

    await harness.restart()

    async with harness.client.events(replay=True) as events:
        resumed, answer = await take(events, 2, types={MESSAGE_OUT})
    assert resumed.data["kind"] == "resumed"
    assert resumed.thread_id == sent.thread_id
    assert answer.data["kind"] == "message"
    view = await harness.client.get_thread(sent.thread_id)
    assert [m.message for m in view.messages if isinstance(m.message, UserMessage)] == [
        UserMessage("hi")
    ]
    assert assistant_texts([m.message for m in view.messages]) == ["picked up again"]


async def test_a_restart_with_nothing_interrupted_sends_no_notification(
    harness: AgentHarness,
) -> None:
    harness.provider.add("one", "two")
    await harness.client.send("hi")
    async with harness.client.events(replay=True) as events:
        [first] = await take(events, 1, types={MESSAGE_OUT})
    await harness.client.ack([first.data["id"]])

    await harness.restart()
    await harness.client.send("again")

    assert await out_kinds(harness, 1) == ["message"]


async def test_resume_continues_after_the_last_persisted_step(harness: AgentHarness) -> None:
    harness.provider.add(
        CallTool("bash", {"command": "echo step >> steps.txt"}),
        Reply("never delivered", gate=asyncio.Event()),
        "finished",
    )
    sent = await harness.client.send_message("go")
    await eventually(lambda: len(harness.provider.calls) == 2)

    await harness.restart()

    assert await out_kinds(harness, 2) == ["resumed", "message"]
    assert (harness.workspace / "steps.txt").read_text() == "step\n"  # not run a second time
    resumed_call = harness.provider.calls[2][1]
    assert any(isinstance(m, ToolResultMessage) for m in resumed_call.messages)
    view = await harness.client.get_thread(sent.thread_id)
    kinds = [type(m.message).__name__ for m in view.messages]
    assert kinds == ["UserMessage", "AssistantMessage", "ToolResultMessage", "AssistantMessage"]


async def test_a_tool_call_cut_off_by_the_restart_is_run_again(harness: AgentHarness) -> None:
    # The first run blocks (and is killed with the Agent); the second finds the file and returns.
    command = "echo run >> runs.txt; [ \"$(wc -l < runs.txt | tr -d ' ')\" -ge 2 ] || sleep 600"
    harness.provider.add(CallTool("bash", {"command": command}), "done")
    sent = await harness.client.send_message("go")
    runs = harness.workspace / "runs.txt"
    await eventually(lambda: runs.exists() and runs.read_text() == "run\n")

    await harness.restart()

    assert await out_kinds(harness, 2) == ["resumed", "message"]
    assert runs.read_text() == "run\nrun\n"
    view = await harness.client.get_thread(sent.thread_id)
    results = [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]
    assert len(results) == 1
    assert not results[0].is_error
    assert assistant_texts([m.message for m in view.messages]) == ["", "done"]


async def test_a_reply_stored_just_before_the_crash_is_not_asked_for_again(
    harness: AgentHarness,
) -> None:
    async def never_completes(*args: object, **kwargs: object) -> None:
        await asyncio.Event().wait()

    # The crash: the Agent dies after the final reply was stored, before the work completed.
    harness.agent.storage.complete_work = never_completes  # type: ignore[method-assign]
    harness.provider.add("the answer", "must not be asked for")
    sent = await harness.client.send_message("question")

    async def reply_is_stored() -> bool:
        view = await harness.client.get_thread(sent.thread_id)
        return len(view.messages) == 2

    await eventually(reply_is_stored)

    await harness.restart()

    assert await out_kinds(harness, 2) == ["resumed", "message"]
    assert len(harness.provider.calls) == 1
    view = await harness.client.get_thread(sent.thread_id)
    assert assistant_texts([m.message for m in view.messages]) == ["the answer"]


async def test_an_interrupted_run_goes_ahead_of_work_waiting_in_the_queue(
    harness: AgentHarness,
) -> None:
    gate = asyncio.Event()
    harness.provider.add(Fail("flaky"), Reply("never delivered", gate=gate))
    async with harness.client.events() as events:
        first = await harness.client.send_message("task A")
        [retrying] = await take(events, 1, types={REPLY_RETRYING})
    second = await harness.client.send_message("task B")
    await eventually(lambda: len(harness.provider.calls) == 2)  # B is running, A is waiting
    await harness.clock.advance(retrying.data["retry_in"])  # A is due too, but B is busy

    await harness.restart()
    harness.provider.add(last_user_text, last_user_text)

    async def both_answered() -> bool:
        views = [await harness.client.get_thread(t) for t in (first.thread_id, second.thread_id)]
        return all(len(v.messages) == 2 for v in views)

    await eventually(both_answered)
    assert [last_user_text(ctx) for _, ctx in harness.provider.calls[2:]] == [
        "task B",
        "task A",
    ]


# Runs started by Tasks go through the same handling as chats


async def test_a_run_started_by_a_task_is_retried_then_dead_lettered(harness: AgentHarness) -> None:
    harness.provider.add(Fail("rate limited"), "Y is done")
    await harness.client.create_timer("do Y", in_seconds=60)
    await harness.clock.advance(60)
    await eventually(lambda: len(harness.provider.calls) == 1)
    await harness.clock.advance(3600)

    async def answered() -> bool:
        threads = await harness.client.list_threads()
        return len(threads) == 1 and "Y is done" in threads[0].last_message.message.text

    await eventually(answered)

    three_failures(harness)
    await harness.client.create_timer("do Z", in_seconds=60)
    await harness.clock.advance(60)

    async def failed() -> bool:
        await harness.clock.advance(3600)
        return any(t.thread.failed for t in await harness.client.list_threads())

    await eventually(failed)
