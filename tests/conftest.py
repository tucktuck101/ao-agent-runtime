from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from tests.support import AgentHarness


@pytest.fixture
async def harness(tmp_path: Path) -> AsyncIterator[AgentHarness]:
    h = AgentHarness(tmp_path)
    await h.start()
    yield h
    await h.stop()
