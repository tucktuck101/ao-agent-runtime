"""The Work in contract that Approvals (#7) build on: parked work is outside the queue and is
never mistaken for an interrupted Run."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pukumahi.data.sqlite import SqliteStorage

NOW = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)


@pytest.fixture
async def storage(tmp_path: Path) -> AsyncIterator[SqliteStorage]:
    store = await SqliteStorage.open(tmp_path / "work.db")
    yield store
    await store.close()


async def test_parked_work_is_not_requeued_as_interrupted_nor_claimed(
    storage: SqliteStorage,
) -> None:
    await storage.submit_chat(None, "needs approval", NOW)
    await storage.submit_chat(None, "interrupted", NOW)
    parked = await storage.claim_next_work(NOW)
    assert parked is not None
    await storage.park_work(parked.id, NOW)
    running = await storage.claim_next_work(NOW)
    assert running is not None

    interrupted = await storage.requeue_interrupted(NOW)

    assert [item.id for item in interrupted] == [running.id]
    again = await storage.claim_next_work(NOW)
    assert again is not None
    assert again.id == running.id
    assert await storage.claim_next_work(NOW) is None  # the parked one stays out of the queue


async def test_unparked_work_is_claimable_again_and_parking_is_not_an_attempt(
    storage: SqliteStorage,
) -> None:
    await storage.submit_chat(None, "needs approval", NOW)
    item = await storage.claim_next_work(NOW)
    assert item is not None
    await storage.park_work(item.id, NOW)

    await storage.unpark_work(item.id, NOW)

    resumed = await storage.claim_next_work(NOW)
    assert resumed is not None
    assert (resumed.id, resumed.attempts) == (item.id, 1)
