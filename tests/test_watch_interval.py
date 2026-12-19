"""Issue #26: the Agent never creates a Watch with an interval the person did not give.

Spec #2 story 39. `create_watch` takes an interval only when it is one the person said, in
their own words, in the request being answered. Driven through the client with the scripted
provider playing a model that makes an interval up (what `qwen/qwen3-coder-next` did), and
at the `stated_intervals` seam for how the person's words are read.
"""

import pytest

from pukumahi.data.storage import Task
from pukumahi.harness.intervals import stated_intervals
from pukumahi.harness.messages import ToolResultMessage
from pukumahi.harness.providers.fake import CallTool
from tests.support import AgentHarness

REQUEST = "Watch the notes folder in my workspace and summarise what changed"


def watch(interval: float | None, call_id: str = "w1") -> CallTool:
    arguments: dict[str, object] = {"prompt": "summarise what changed", "folder": "notes"}
    if interval is not None:
        arguments["interval_seconds"] = interval
    return CallTool("create_watch", arguments, id=call_id)


async def watches(harness: AgentHarness) -> list[Task]:
    return await harness.client.list_tasks()


async def tool_results(harness: AgentHarness, thread_id: str) -> list[ToolResultMessage]:
    view = await harness.client.get_thread(thread_id)
    return [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]


@pytest.fixture(autouse=True)
def notes(harness: AgentHarness) -> None:
    (harness.workspace / "notes").mkdir()


# A model that makes an interval up


async def test_an_interval_the_person_did_not_give_creates_no_watch_and_tells_the_model_to_ask(
    harness: AgentHarness,
) -> None:
    harness.provider.add(watch(60), "How often should I check the notes folder?")

    reply = await harness.client.send(REQUEST)

    assert reply.error is None
    assert await watches(harness) == []
    [result] = await tool_results(harness, reply.thread_id)
    assert result.is_error
    assert "has not said how often" in result.text
    assert "ask" in result.text.lower()


async def test_a_model_that_leaves_the_interval_out_is_told_to_ask_as_well(
    harness: AgentHarness,
) -> None:
    harness.provider.add(watch(None), "How often should I check?")

    reply = await harness.client.send(REQUEST)

    assert await watches(harness) == []
    [result] = await tool_results(harness, reply.thread_id)
    assert result.is_error and "has not said how often" in result.text


async def test_the_model_asks_and_the_person_answers_in_the_same_thread(
    harness: AgentHarness,
) -> None:
    harness.provider.add(
        watch(60),
        "How often should I check the notes folder?",
        watch(600, "w2"),
        "Watching notes every 10 minutes.",
    )

    first = await harness.client.send(REQUEST)
    assert await watches(harness) == []
    second = await harness.client.send("every 10 minutes", first.thread_id)

    assert second.error is None
    [task] = await watches(harness)
    assert (task.kind, task.status, task.trigger["interval"]) == ("watch", "active", 600)
    assert task.trigger["folder"] == "notes"


@pytest.mark.parametrize("answer", ["10 minutes", "10m", "every 10 min", "ok, 10 minutes is fine"])
async def test_a_bare_answer_to_the_question_is_an_interval_too(
    harness: AgentHarness, answer: str
) -> None:
    harness.provider.add(watch(60), "How often?", watch(600, "w2"), "Done.")

    first = await harness.client.send(REQUEST)
    await harness.client.send(answer, first.thread_id)

    [task] = await watches(harness)
    assert task.trigger["interval"] == 600


async def test_an_interval_said_earlier_in_the_request_counts_after_a_clarifying_question(
    harness: AgentHarness,
) -> None:
    harness.provider.add("Which folder?", watch(600), "Watching notes.")

    first = await harness.client.send("Watch a folder every 10 minutes and summarise the changes")
    await harness.client.send("notes", first.thread_id)

    [task] = await watches(harness)
    assert task.trigger["interval"] == 600


async def test_an_interval_given_for_one_watch_is_not_reused_for_the_next(
    harness: AgentHarness,
) -> None:
    harness.provider.add(
        watch(300),
        "Watching notes.",
        CallTool(
            "create_watch",
            {"prompt": "summarise", "folder": ".", "interval_seconds": 300},
            id="w2",
        ),
        "How often for the whole workspace?",
    )

    first = await harness.client.send("Watch notes every 5 minutes and summarise changes")
    assert len(await watches(harness)) == 1
    await harness.client.send("Now watch the whole workspace too", first.thread_id)

    assert len(await watches(harness)) == 1  # the second Watch was not created
    results = await tool_results(harness, first.thread_id)
    assert [r.is_error for r in results] == [False, True]


# A person who did give the interval

STATED = [
    ("Watch notes every 5 minutes and summarise", 300),
    ("Check the notes folder hourly and summarise", 3600),
    ("Watch notes, each 30s, tell me what changed", 30),
    ("Watch notes every half hour", 1800),
    ("Watch notes once a day", 86400),
]


@pytest.mark.parametrize(("request_text", "seconds"), STATED)
async def test_a_request_that_gives_the_interval_creates_the_watch_in_one_step(
    harness: AgentHarness, request_text: str, seconds: float
) -> None:
    harness.provider.add(watch(seconds), "Created.")

    reply = await harness.client.send(request_text)

    assert reply.error is None
    [task] = await watches(harness)
    assert (task.status, task.trigger["interval"]) == ("active", seconds)
    [result] = await tool_results(harness, reply.thread_id)
    assert not result.is_error


async def test_a_number_that_is_not_what_the_person_said_is_corrected_not_accepted(
    harness: AgentHarness,
) -> None:
    harness.provider.add(watch(60), watch(300, "w2"), "Watching every 5 minutes.")

    reply = await harness.client.send("Watch notes every 5 minutes and summarise what changed")

    [task] = await watches(harness)  # the second call, with what they said
    assert task.trigger["interval"] == 300
    first, second = await tool_results(harness, reply.thread_id)
    assert first.is_error and "300" in first.text and "5m" in first.text
    assert not second.is_error


async def test_a_time_that_is_not_how_often_is_not_an_interval(harness: AgentHarness) -> None:
    harness.provider.add(watch(300), "How often?")

    reply = await harness.client.send("Watch notes and summarise the changes of the last 5 minutes")

    assert await watches(harness) == []
    [result] = await tool_results(harness, reply.thread_id)
    assert result.is_error


# What counts as an interval in the person's words


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("every 5 minutes", 300),
        ("Every 5 Minutes", 300),
        ("every 5 min", 300),
        ("every 5 mins.", 300),
        ("every 10m", 600),
        ("every 30s", 30),
        ("each 30s", 30),
        ("every 90 seconds", 90),
        ("every 2h", 7200),
        ("every 2 hrs", 7200),
        ("every 1h30m", 5400),
        ("every 1h 30m", 5400),
        ("every 1 hour 30 minutes", 5400),
        ("every 1 hour and 30 minutes", 5400),
        ("every 1.5 hours", 5400),
        ("every minute", 60),
        ("every hour", 3600),
        ("every day", 86400),
        ("every week", 604800),
        ("every other day", 172800),
        ("every five minutes", 300),
        ("every twenty-five minutes", 1500),
        ("every twenty five minutes", 1500),
        ("every fifteen seconds", 15),
        ("every half hour", 1800),
        ("every half an hour", 1800),
        ("every half-hour", 1800),
        ("every quarter of an hour", 900),
        ("every two and a half hours", 9000),
        ("every hour and a half", 5400),
        ("every an hour and a half", 5400),
        ("hourly", 3600),
        ("Daily", 86400),
        ("weekly", 604800),
        ("once an hour", 3600),
        ("once a day", 86400),
        ("twice an hour", 1800),
        ("three times a day", 28800),
        ("at an interval of 5 minutes", 300),
        ("with an interval of 2 hours", 7200),
        ("a 5-minute interval", 300),
        ("at 10 minute intervals", 600),
        ("watch notes, every 10 minutes, and summarise", 600),
        ("10 minutes", 600),
        ("10m", 600),
        ("every 10 minutes please", 600),
        ("about 10 minutes", 600),
        ("ok, 10 minutes is fine", 600),
        ("an hour", 3600),
        ("half an hour", 1800),
        ("30 seconds", 30),
    ],
)
def test_the_intervals_people_state_are_read(text: str, seconds: float) -> None:
    assert stated_intervals(text) == {seconds}


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Watch the notes folder and summarise what changed",
        "summarise the last 5 minutes of changes",
        "in 5 minutes remind me",
        "after 10 minutes",
        "check at 5pm",
        "I have 5 minutes",
        "every file in notes",
        "each time something changes",
        "every 0 minutes",
        "never every",
        "watch my notes (10 files)",
        "every 5 months",
        "every 5 meters",
        "every weekday",
        "How often? Maybe sometimes",
    ],
)
def test_what_is_not_an_interval_is_not_read_as_one(text: str) -> None:
    assert stated_intervals(text) == set()


def test_every_interval_the_person_gave_is_a_candidate() -> None:
    assert stated_intervals("every 5 minutes, or hourly if that is too much") == {300, 3600}
