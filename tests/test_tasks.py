"""Ticket #9: Schedules and Timers.

Driven through the client API and the `pukumahi` command line with the scripted provider. Time
is the harness's `ManualClock` (2026-01-01 08:00 UTC = Thursday 21:00 in the harness's local
zone, Pacific/Auckland, which is on NZDT, UTC+13, until 2026-04-05).
"""

from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from pukumahi.config import local_timezone
from pukumahi.data.storage import Task
from pukumahi.harness.agent_config import ConfigError
from pukumahi.harness.clock import ManualClock
from pukumahi.harness.durations import parse_duration
from pukumahi.harness.events import MESSAGE_OUT, TASK_FIRED
from pukumahi.harness.messages import ToolResultMessage, UserMessage
from pukumahi.harness.providers.fake import CallTool
from pukumahi.harness.tools import Block, Decision
from tests.support import AgentHarness, configured_prompt, eventually, take


async def pass_time(harness: AgentHarness, seconds: float) -> None:
    """Move the clock and let the Scheduler look at what is due (the loop does the same on
    its own; calling `tick` makes a "nothing fired" check certain instead of hopeful)."""
    await harness.clock.advance(seconds)
    await harness.agent.scheduler.tick()


async def run_threads(harness: AgentHarness) -> list[str]:
    """Threads in the Inbox started by Runs, oldest first: first message is the Task prompt."""
    summaries = await harness.client.list_threads()
    return [s.thread.id for s in reversed(summaries)]


async def first_message(harness: AgentHarness, thread_id: str) -> str:
    view = await harness.client.get_thread(thread_id)
    first = view.messages[0].message
    assert isinstance(first, UserMessage)
    return first.text


async def wait_for_threads(harness: AgentHarness, count: int) -> list[str]:
    async def enough() -> bool:
        return len(await run_threads(harness)) >= count

    await eventually(enough)
    threads = await run_threads(harness)
    assert len(threads) == count
    return threads


async def only_task(harness: AgentHarness) -> Task:
    [task] = await harness.client.list_tasks()
    return task


# Schedules


async def test_agent_turns_a_plain_language_request_into_a_schedule_and_reports_it(
    harness: AgentHarness,
) -> None:
    gate_asked: list[str] = []

    async def gate(*args: object) -> Decision:
        gate_asked.append("asked")
        return Block("no")

    harness.agent.gate = gate
    harness.provider.add(
        CallTool("create_schedule", {"cron": "0 8 * * 1-5", "prompt": "check X"}, id="c1"),
        "Created: every weekday at 8, cron 0 8 * * 1-5 (Pacific/Auckland).",
    )

    result = await harness.client.send("every weekday at 8, check X")

    assert result.error is None
    assert gate_asked == []  # Task Tools are not gated by Permissions: no Approval
    task = await only_task(harness)
    assert (task.kind, task.prompt, task.status) == ("schedule", "check X", "active")
    assert task.trigger == {"cron": "0 8 * * 1-5", "tz": "Pacific/Auckland"}
    view = await harness.client.get_thread(result.thread_id)
    [tool_result] = [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]
    assert not tool_result.is_error
    # What the Agent is told, so it can report it: cron, local zone, next runs in local time
    assert "0 8 * * 1-5" in tool_result.text
    assert "Pacific/Auckland" in tool_result.text
    assert "2026-01-02 08:00 NZDT" in tool_result.text
    assert "2026-01-05 08:00 NZDT" in tool_result.text  # Friday's run, then Monday's
    assert "2026-01-06 08:00 NZDT" in tool_result.text
    # The model is told what time it is (it cannot know) and in which zone
    [first_call, *_] = harness.provider.calls
    prompt = first_call[1].system_prompt
    assert configured_prompt(prompt) == "You are a test agent."
    assert "Thursday 2026-01-01 21:00 (Pacific/Auckland)" in prompt


async def test_a_schedule_runs_in_the_local_time_zone_each_run_a_new_thread(
    harness: AgentHarness,
) -> None:
    harness.provider.add("friday result", "monday result")
    await harness.cli("send", "/schedule 0 8 * * 1-5 check X")
    task = await only_task(harness)
    assert task.next_due_at == datetime(2026, 1, 1, 19, 0, tzinfo=UTC)  # Fri 08:00 NZDT

    await pass_time(harness, 11 * 3600 - 60)  # Thursday 20:59 UTC... one minute before 08:00
    assert await run_threads(harness) == []

    await pass_time(harness, 60)  # Friday 08:00 local
    [friday] = await wait_for_threads(harness, 1)
    assert await first_message(harness, friday) == "check X"

    await pass_time(harness, 24 * 3600)  # Saturday 08:00: not a weekday
    await pass_time(harness, 24 * 3600)  # Sunday
    assert len(await run_threads(harness)) == 1
    await pass_time(harness, 24 * 3600)  # Monday 08:00
    [_, monday] = await wait_for_threads(harness, 2)
    assert monday != friday
    task = await only_task(harness)
    assert task.run_count == 2
    assert task.next_due_at == datetime(2026, 1, 5, 19, 0, tzinfo=UTC)  # Tuesday 08:00 NZDT


async def test_a_run_tells_the_agent_the_prompt_and_notifies_with_the_result(
    harness: AgentHarness,
) -> None:
    harness.provider.add("Nothing new for X.")
    await harness.client.create_schedule("0 8 * * *", "check X")
    async with harness.client.events() as events:
        await pass_time(harness, 11 * 3600)
        fired, out = await take(events, 2, types={TASK_FIRED, MESSAGE_OUT})

    assert fired.type == TASK_FIRED
    assert out.type == MESSAGE_OUT and out.thread_id == fired.thread_id  # a Notification
    assert out.data["kind"] == "message"
    [model_call] = harness.provider.calls
    assert [m.text for m in model_call[1].messages if isinstance(m, UserMessage)] == ["check X"]
    [summary] = await harness.client.list_threads()  # the Inbox: new Thread, unread
    assert summary.thread.id == fired.thread_id and summary.unread
    assert (await first_message(harness, fired.thread_id)) == "check X"


async def test_a_fixed_time_schedule_fires_once_when_clocks_go_back(
    harness: AgentHarness,
) -> None:
    # 02:30 happens twice on 2026-04-05 in Auckland (NZDT -> NZST at 03:00): fire at the first.
    harness.clock = ManualClock(datetime(2026, 4, 4, 12, 0, tzinfo=UTC))
    await harness.restart()
    harness.provider.add("one", "two")
    await harness.client.create_schedule("30 2 * * *", "daily")

    await pass_time(harness, 90 * 60 - 60)  # 13:29 UTC
    assert await run_threads(harness) == []
    await pass_time(harness, 60)  # 02:30 NZDT, the first time
    await wait_for_threads(harness, 1)
    await pass_time(harness, 3600)  # 02:30 NZST, the second time
    assert len(await run_threads(harness)) == 1
    assert (await only_task(harness)).next_due_at == datetime(2026, 4, 5, 14, 30, tzinfo=UTC)
    await pass_time(harness, 25 * 3600)  # the next day
    await wait_for_threads(harness, 2)


async def test_a_schedule_in_a_skipped_hour_fires_when_clocks_go_forward(
    harness: AgentHarness,
) -> None:
    # 02:30 does not exist on 2026-03-08 in New York; cron runs it at 03:00 EDT, not never.
    harness.timezone = ZoneInfo("America/New_York")
    harness.clock = ManualClock(datetime(2026, 3, 7, 12, 0, tzinfo=UTC))
    await harness.restart()
    await harness.client.create_schedule("30 2 * * *", "daily")

    assert (await only_task(harness)).next_due_at == datetime(2026, 3, 8, 7, 0, tzinfo=UTC)


# Timers


async def test_a_timer_fires_once(harness: AgentHarness) -> None:
    harness.provider.add("did Y")
    result = await harness.cli("send", "/timer 2h do Y")
    assert result.code == 0
    assert "2026-01-01 23:00 NZDT" in result.stdout  # 08:00 UTC + 2h = 23:00 local

    await pass_time(harness, 2 * 3600 - 1)
    assert await run_threads(harness) == []
    await pass_time(harness, 1)
    [thread] = await wait_for_threads(harness, 1)
    assert await first_message(harness, thread) == "do Y"
    assert await harness.client.list_tasks() == []  # done, so no longer listed

    await pass_time(harness, 7 * 24 * 3600)
    assert await run_threads(harness) == [thread]


async def test_the_scheduler_loop_fires_due_tasks_on_its_own(harness: AgentHarness) -> None:
    harness.provider.add("done")
    await harness.client.create_timer("do Y", in_seconds=600)
    await harness.clock.advance(600)  # nobody calls tick: the loop must wake by itself
    [thread] = await wait_for_threads(harness, 1)
    assert await first_message(harness, thread) == "do Y"


async def test_a_timer_at_a_local_time_and_in_plain_language(harness: AgentHarness) -> None:
    harness.provider.add(
        CallTool("create_timer", {"prompt": "do Y", "in_seconds": 7200}, id="t1"), "Timer set."
    )
    result = await harness.client.send("in two hours, do Y")
    assert result.error is None
    assert (await only_task(harness)).next_due_at == datetime(2026, 1, 1, 10, 0, tzinfo=UTC)

    out = await harness.cli("send", "/timer 2026-01-02T09:30 later")
    assert "2026-01-02 09:30 NZDT" in out.stdout
    later = (await harness.client.list_tasks())[1]
    assert later.next_due_at == datetime(2026, 1, 1, 20, 30, tzinfo=UTC)  # 09:30 NZDT

    view = await harness.client.get_thread(result.thread_id)
    [tool_result] = [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]
    assert "2026-01-01 23:00 NZDT" in tool_result.text


async def test_a_timer_missed_while_the_agent_was_down_fires_once_on_return(
    harness: AgentHarness,
) -> None:
    harness.provider.add("late result")
    await harness.client.create_timer("do Y", in_seconds=3600)
    await harness.client.create_schedule("0 * * * *", "hourly")
    await harness.stop()

    await harness.clock.advance(5 * 3600)  # the Agent is down for five hours
    await harness.start()

    threads = await wait_for_threads(harness, 2)  # the Timer once, the Schedule once
    assert {await first_message(harness, t) for t in threads} == {"do Y", "hourly"}
    [schedule] = await harness.client.list_tasks()
    assert schedule.run_count == 1  # five missed hourly firings coalesce into one
    assert schedule.next_due_at == datetime(
        2026, 1, 1, 14, 0, tzinfo=UTC
    )  # from now, not from 09:00
    await harness.restart()  # restarting must not fire anything again
    await harness.agent.scheduler.tick()
    assert len(await run_threads(harness)) == 2


# List and cancel


async def test_list_and_cancel_with_slash_commands(harness: AgentHarness) -> None:
    harness.provider.add("done Y")
    assert (await harness.cli("send", "/list")).stdout == "No active Tasks.\n"
    await harness.cli("send", "/schedule 0 8 * * 1-5 check X")
    await harness.cli("send", "/timer 30m do Y")

    listing = (await harness.cli("send", "/list")).stdout
    assert (
        "#1 schedule: cron `0 8 * * 1-5` (Pacific/Auckland), next 2026-01-02 08:00 NZDT" in listing
    )
    assert "| check X" in listing
    assert "#2 timer: once, at 2026-01-01 21:30 NZDT | do Y" in listing

    cancelled = await harness.cli("send", "/cancel 1")
    assert cancelled.code == 0 and "Cancelled #1 schedule" in cancelled.stdout
    assert [t.id for t in await harness.client.list_tasks()] == [2]
    await pass_time(harness, 24 * 3600)  # the Timer fires; the cancelled Schedule was due too
    [thread] = await wait_for_threads(harness, 1)
    assert await first_message(harness, thread) == "do Y"


async def test_cancelling_a_timer_stops_it_firing(harness: AgentHarness) -> None:
    task = await harness.client.create_timer("do Y", in_seconds=60)
    await harness.client.cancel_task(task.id)

    await pass_time(harness, 3600)

    assert await run_threads(harness) == []
    assert await harness.client.list_tasks() == []


async def test_list_and_cancel_in_plain_language(harness: AgentHarness) -> None:
    await harness.client.create_schedule("0 8 * * 1-5", "check X")
    harness.provider.add(
        CallTool("list_tasks", {}, id="l1"),
        CallTool("cancel_task", {"id": 1}, id="c1"),
        CallTool("list_tasks", {}, id="l2"),
        "Cancelled the weekday check.",
    )

    result = await harness.client.send("what is scheduled? cancel it")

    assert result.error is None
    view = await harness.client.get_thread(result.thread_id)
    results = [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]
    assert "#1 schedule: cron `0 8 * * 1-5` (Pacific/Auckland)" in results[0].text
    assert results[1].text.startswith("Cancelled: #1 schedule") and not results[1].is_error
    assert results[2].text == "No active Tasks."
    assert await harness.client.list_tasks() == []


# Bad input


@pytest.mark.parametrize(
    ("command", "message"),
    [
        ('/schedule "61 * * * *" check X', "Bad minute"),
        ('/schedule "0 8 * *" check X', "5 fields"),
        ('/schedule "0 0 8 * * *" check X', "5 fields"),
        ("/timer 2020-01-01T09:00 too late", "not in the future"),
        ("/timer tomorrow do Y", "not a date and time"),
        ("/cancel 99", "no such task: 99"),
    ],
)
async def test_the_agent_refuses_bad_requests_and_stores_nothing(
    harness: AgentHarness, command: str, message: str
) -> None:
    result = await harness.cli("send", command)

    assert result.code == 1
    assert message in result.stderr
    assert await harness.client.list_tasks() == []


@pytest.mark.parametrize(
    "command",
    [
        "/schedule",
        "/schedule 0 8 * * *",
        "/timer",
        "/timer 2h",
        "/cancel",
        "/cancel soon",
        "/list now",
    ],
)
async def test_slash_usage_errors_exit_2(harness: AgentHarness, command: str) -> None:
    result = await harness.cli("send", command)

    assert result.code == 2
    assert result.stderr.startswith("error: usage:")
    assert result.stdout == ""


async def test_cancelling_a_finished_task_is_refused(harness: AgentHarness) -> None:
    task = await harness.client.create_timer("do Y", in_seconds=60)
    await harness.client.cancel_task(task.id)

    result = await harness.cli("send", f"/cancel {task.id}")

    assert result.code == 1
    assert "already cancelled" in result.stderr


async def test_a_bad_cron_from_the_model_comes_back_as_an_error_it_can_fix(
    harness: AgentHarness,
) -> None:
    harness.provider.add(
        CallTool("create_schedule", {"cron": "every day at 8", "prompt": "x"}, id="c1"),
        CallTool("create_schedule", {"cron": "0 8 * * *", "prompt": "x"}, id="c2"),
        "Fixed.",
    )

    result = await harness.client.send("every day at 8, x")

    view = await harness.client.get_thread(result.thread_id)
    first, second = [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]
    assert first.is_error and "5 fields" in first.text
    assert not second.is_error
    assert (await only_task(harness)).trigger["cron"] == "0 8 * * *"


async def test_tasks_survive_a_restart(harness: AgentHarness) -> None:
    await harness.client.create_schedule("0 8 * * 1-5", "check X")

    await harness.restart()

    task = await only_task(harness)
    assert (task.prompt, task.trigger["cron"], task.status) == ("check X", "0 8 * * 1-5", "active")


# Time zone and helpers


def test_the_local_time_zone_comes_from_tz_then_etc_localtime_then_utc(tmp_path: Path) -> None:
    zoneinfo = tmp_path / "zoneinfo" / "Pacific"
    zoneinfo.mkdir(parents=True)
    (zoneinfo / "Auckland").write_text("")
    localtime = tmp_path / "localtime"
    localtime.symlink_to(zoneinfo / "Auckland")

    assert str(local_timezone({"TZ": "Europe/Paris"}, localtime)) == "Europe/Paris"
    assert str(local_timezone({}, localtime)) == "Pacific/Auckland"
    assert str(local_timezone({}, tmp_path / "missing")) == "UTC"
    with pytest.raises(ConfigError, match="Mars/Olympus"):
        local_timezone({"TZ": "Mars/Olympus"}, localtime)


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("90s", 90), ("30m", 1800), ("2h", 7200), ("1d", 86400), ("1h30m", 5400), ("2H", 7200)],
)
def test_durations(text: str, seconds: int) -> None:
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "0m", "2", "h", "2x", "2026-01-02T09:30", "1h 30m"])
def test_not_durations(text: str) -> None:
    assert parse_duration(text) is None
