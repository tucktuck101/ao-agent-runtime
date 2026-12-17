import asyncio

from pukumahi.harness.clock import ManualClock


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
