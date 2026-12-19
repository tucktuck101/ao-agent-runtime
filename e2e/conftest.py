import os
from collections.abc import Iterator

import pytest

from e2e.stack import E2E_NAME as NAME
from e2e.stack import Stack

# `PUKUMAHI_E2E_NAME` and `PUKUMAHI_E2E_PORT` let two checkouts run `make e2e` side by side: each
# needs its own compose projects, image tag and ports.
PORT = int(os.environ.get("PUKUMAHI_E2E_PORT", "18766"))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> object:
    report = yield
    setattr(item, f"report_{call.when}", report)
    return report


def _running(request: pytest.FixtureRequest, name: str, port: int) -> Iterator[Stack]:
    stack = Stack(name, port)
    try:
        stack.up()
        yield stack
    finally:
        report = getattr(request.node, "report_call", None)
        if report is None or report.failed:
            print(f"\n--- agent log ({name}) ---\n{stack.logs()}")
        stack.destroy()


@pytest.fixture
def stack(request: pytest.FixtureRequest) -> Iterator[Stack]:
    """A fresh Agent in a container, with empty state; torn down afterwards."""
    yield from _running(request, NAME, PORT)


@pytest.fixture
def second_stack(request: pytest.FixtureRequest) -> Iterator[Stack]:
    """Another one, running beside `stack`."""
    yield from _running(request, f"{NAME}2", PORT + 1)
