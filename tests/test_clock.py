import asyncio
from collections.abc import Callable

import pytest

from pukumahi.harness.clock import FastForwardClock, ManualClock


async def test_sleeper_wakes_only_when_the_clock_reaches_its_time() -> None:
    clock = ManualClock()
    woke = asyncio.Event()

    async def sleeper() -> None:
        await clock.sleep(60)
        woke.set()

    task = asyncio.create_task(sleeper())
    await asyncio.sleep(0)
    await clock.advance(59)
    assert not woke.is_set()
    await clock.advance(1)
    await task
    assert woke.is_set()


@pytest.mark.parametrize("make_clock", [ManualClock, FastForwardClock])
async def test_a_sleep_is_measured_from_the_call_not_from_when_its_task_first_runs(
    make_clock: Callable[[], ManualClock | FastForwardClock],
) -> None:
    clock = make_clock()
    # the sleep is requested, but its task has not run yet when the clock moves
    sleeping = asyncio.ensure_future(clock.sleep(60))

    await clock.advance(60)

    await asyncio.wait_for(sleeping, 1)
