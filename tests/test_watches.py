"""Ticket #10: Watches.

Driven through the client API and the `pukumahi` command line with the scripted provider and
the harness's `ManualClock`. Folders are real temp folders in the workspace; URLs are served
by a local aiohttp stub on 127.0.0.1, never the network. A poll happens when the clock reaches
the Watch's next check; the first poll only records a baseline.
"""

import os
import shutil
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from aiohttp import web

from pukumahi.data.storage import Task
from pukumahi.harness.events import MESSAGE_OUT, TASK_FIRED
from pukumahi.harness.messages import ToolResultMessage, UserMessage
from pukumahi.harness.providers.fake import CallTool
from pukumahi.harness.tools import Block, Decision
from tests.support import AgentHarness, eventually, take

EVERY_5_MIN = 300


async def poll(harness: AgentHarness, seconds: float = EVERY_5_MIN) -> None:
    """Move the clock and let the Scheduler poll what is due, waiting until every poll has
    finished (the Scheduler's own loop may be the one doing it)."""
    await harness.clock.advance(seconds)
    await harness.agent.scheduler.tick()

    async def settled() -> bool:
        now = harness.clock.now()
        return all(t.next_due_at is None or t.next_due_at > now for t in await tasks(harness))

    await eventually(settled)


async def tasks(harness: AgentHarness) -> list[Task]:
    return await harness.client.list_tasks()


async def run_threads(harness: AgentHarness) -> list[str]:
    summaries = await harness.client.list_threads()
    return [s.thread.id for s in reversed(summaries)]


async def first_message(harness: AgentHarness, thread_id: str) -> str:
    first = (await harness.client.get_thread(thread_id)).messages[0].message
    assert isinstance(first, UserMessage)
    return first.text


async def wait_for_threads(harness: AgentHarness, count: int) -> list[str]:
    async def enough() -> bool:
        return len(await run_threads(harness)) >= count

    await eventually(enough)
    threads = await run_threads(harness)
    assert len(threads) == count
    return threads


def write(folder: Path, name: str, text: str) -> None:
    (folder / name).parent.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text)


@pytest.fixture
def notes(harness: AgentHarness) -> Path:
    folder = harness.workspace / "notes"
    folder.mkdir(parents=True)
    write(folder, "a.txt", "alpha")
    return folder


# A local HTTP server standing in for a web page.


@dataclass
class Page:
    url: str
    body: bytes = b"version 1"
    etag: bool = True  # answer conditional requests with 304 while the body is unchanged
    status: int = 200
    seen: list[str | None] = field(default_factory=list)  # If-None-Match of each request

    def _etag(self) -> str:
        return f'"{hash(self.body)}"'

    async def handle(self, request: web.Request) -> web.StreamResponse:
        self.seen.append(request.headers.get("If-None-Match"))
        if self.status != 200:
            return web.Response(status=self.status)
        if self.etag and request.headers.get("If-None-Match") == self._etag():
            return web.Response(status=304)
        headers = {"ETag": self._etag()} if self.etag else {}
        return web.Response(body=self.body, headers=headers)


@pytest.fixture
async def page() -> AsyncIterator[Page]:
    stub = Page("")
    app = web.Application()
    app.router.add_get("/page", stub.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    stub.url = f"http://127.0.0.1:{port}/page"
    yield stub
    await runner.cleanup()


# Folder Watches


async def test_a_folder_watch_polls_at_the_interval_and_fires_only_on_change(
    harness: AgentHarness, notes: Path
) -> None:
    harness.provider.add("summary of b")
    task = await harness.client.create_watch("summarise what changed", 600, folder="notes")
    assert (task.kind, task.status) == ("watch", "active")
    assert task.trigger["folder"] == "notes" and task.trigger["interval"] == 600
    assert task.next_due_at is not None
    assert (task.next_due_at - harness.clock.now()).total_seconds() == 600

    await poll(harness, 600)  # the first poll is a baseline: the folder is not "changed"
    assert await run_threads(harness) == []
    await poll(harness, 600)  # nothing changed
    assert await run_threads(harness) == []

    write(notes, "b.txt", "bravo")
    await poll(harness, 599)  # not due yet: the change is not looked at
    assert await run_threads(harness) == []
    await poll(harness, 1)
    [thread] = await wait_for_threads(harness, 1)

    # The Run's Thread starts with the Task's prompt and tells the Agent what changed
    first = await first_message(harness, thread)
    assert first.startswith("summarise what changed\n\n")
    assert "`notes` changed" in first and "Added: b.txt" in first

    await poll(harness, 600)  # the Watch goes on, but the content is as it was after the change
    assert await run_threads(harness) == [thread]
    [still] = await tasks(harness)
    assert (still.id, still.status, still.run_count) == (task.id, "active", 1)


async def test_a_folder_watch_sees_edits_removals_and_files_in_subfolders(
    harness: AgentHarness, notes: Path
) -> None:
    harness.provider.add("r1", "r2", "r3")
    await harness.client.create_watch("react", 60, folder="notes")
    await poll(harness, 60)  # baseline

    write(notes, "a.txt", "alpha, longer")  # edited
    await poll(harness, 60)
    [one] = await wait_for_threads(harness, 1)
    assert "Modified: a.txt" in await first_message(harness, one)

    (notes / "a.txt").unlink()  # removed
    await poll(harness, 60)
    _, two = await wait_for_threads(harness, 2)
    assert "Removed: a.txt" in await first_message(harness, two)

    write(notes, "deep/er/c.txt", "charlie")  # new file in a new subfolder
    await poll(harness, 60)
    *_, three = await wait_for_threads(harness, 3)
    assert f"Added: {Path('deep/er/c.txt')}" in await first_message(harness, three)


async def test_a_change_that_keeps_the_size_is_seen_by_its_modification_time(
    harness: AgentHarness, notes: Path
) -> None:
    harness.provider.add("r1")
    await harness.client.create_watch("react", 60, folder="notes")
    await poll(harness, 60)

    (notes / "a.txt").write_text("ALPHA")  # same length
    stat = (notes / "a.txt").stat()
    os.utime(notes / "a.txt", ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    await poll(harness, 60)

    await wait_for_threads(harness, 1)


async def test_a_folder_watch_keeps_its_baseline_across_a_restart(
    harness: AgentHarness, notes: Path
) -> None:
    harness.provider.add("r1")
    await harness.client.create_watch("react", 60, folder="notes")
    await poll(harness, 60)  # baseline taken
    await harness.restart()

    await poll(harness, 60)  # same content: still no Run
    assert await run_threads(harness) == []
    write(notes, "b.txt", "bravo")
    await poll(harness, 60)
    await wait_for_threads(harness, 1)


async def test_a_folder_that_disappears_is_not_a_change(harness: AgentHarness, notes: Path) -> None:
    await harness.client.create_watch("react", 60, folder="notes")
    await poll(harness, 60)
    shutil.rmtree(notes)

    await poll(harness, 60)

    assert await run_threads(harness) == []
    assert len(await tasks(harness)) == 1  # still watching


async def test_a_watch_run_notifies_with_the_result(harness: AgentHarness, notes: Path) -> None:
    harness.provider.add("b.txt is new.")
    task = await harness.client.create_watch("react", 60, folder="notes")
    await poll(harness, 60)
    write(notes, "b.txt", "bravo")
    async with harness.client.events() as events:
        await poll(harness, 60)
        fired, out = await take(events, 2, types={TASK_FIRED, MESSAGE_OUT})

    assert fired.data["task_id"] == task.id
    assert out.thread_id == fired.thread_id and out.data["kind"] == "message"


# Folder confinement


async def test_a_folder_watch_is_confined_to_the_workspace(
    harness: AgentHarness, notes: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (notes / "escape").symlink_to(outside)
    (notes / "file.txt").write_text("not a folder")
    (harness.workspace / "..x").mkdir()  # starts with dots but is a real, allowed folder

    for folder in ["..", "../outside", str(outside), "notes/escape", "nowhere", "notes/file.txt"]:
        result = await harness.cli("send", f"/watch {folder} 5m react")
        assert result.code == 1, folder
        assert "workspace" in result.stderr or "not a folder" in result.stderr, folder
    assert await tasks(harness) == []

    task = await harness.client.create_watch("react", 60, folder="..x")
    assert task.trigger["folder"] == "..x"


async def test_the_workspace_itself_and_absolute_paths_inside_it_can_be_watched(
    harness: AgentHarness, notes: Path
) -> None:
    root = await harness.client.create_watch("react", 60, folder=".")
    inside = await harness.client.create_watch("react", 60, folder=str(notes))

    assert root.trigger["folder"] == "."
    assert inside.trigger["folder"] == "notes"  # stored relative to the workspace


# URL Watches


async def test_a_url_watch_polls_at_the_interval_and_fires_only_on_change(
    harness: AgentHarness, page: Page
) -> None:
    harness.provider.add("the page changed")
    await harness.client.create_watch("tell me what is new", 900, url=page.url)

    await poll(harness, 899)  # not due: the page is not even fetched
    assert page.seen == []
    await poll(harness, 1)  # baseline
    assert len(page.seen) == 1 and page.seen[0] is None
    assert await run_threads(harness) == []

    await poll(harness, 900)  # unchanged: the server answers 304 to the stored ETag
    assert len(page.seen) == 2 and page.seen[1] is not None
    assert await run_threads(harness) == []

    page.body = b"version 2 is here"
    await poll(harness, 899)
    assert len(page.seen) == 2 and await run_threads(harness) == []
    await poll(harness, 1)
    [thread] = await wait_for_threads(harness, 1)
    first = await first_message(harness, thread)
    assert first.startswith("tell me what is new\n\n")
    assert page.url in first and "version 2 is here" in first  # the Agent sees the new content

    await poll(harness, 900)
    assert await run_threads(harness) == [thread]  # same content again: no second Run


async def test_a_url_watch_compares_content_when_the_server_sends_no_validators(
    harness: AgentHarness, page: Page
) -> None:
    page.etag = False
    harness.provider.add("changed")
    await harness.client.create_watch("react", 60, url=page.url)
    await poll(harness, 60)  # baseline
    await poll(harness, 60)  # full fetch, identical body
    assert await run_threads(harness) == []
    assert page.seen == [None, None]

    page.body = b"something else"
    await poll(harness, 60)

    await wait_for_threads(harness, 1)


async def test_a_url_that_cannot_be_fetched_is_not_a_change(
    harness: AgentHarness, page: Page
) -> None:
    harness.provider.add("changed")
    await harness.client.create_watch("react", 60, url=page.url)
    await poll(harness, 60)  # baseline

    page.status = 503
    await poll(harness, 60)
    await poll(harness, 60)
    assert await run_threads(harness) == []
    assert len(await tasks(harness)) == 1

    page.status = 200  # back, with the same content as the baseline
    await poll(harness, 60)
    assert await run_threads(harness) == []
    page.body = b"new"
    await poll(harness, 60)
    await wait_for_threads(harness, 1)


async def test_a_url_watch_with_nothing_listening_does_not_fire_or_stop(
    harness: AgentHarness, page: Page
) -> None:
    url = page.url.replace("/page", "/gone")  # 404
    await harness.client.create_watch("react", 60, url=url)

    await poll(harness, 60)
    await poll(harness, 60)

    assert await run_threads(harness) == []
    assert len(await tasks(harness)) == 1


@pytest.mark.parametrize("url", ["ftp://example.com/x", "example.com/x", "file:///etc/hosts"])
async def test_only_http_urls_can_be_watched(harness: AgentHarness, url: str) -> None:
    result = await harness.cli("send", f"/watch {url} 5m react")

    assert result.code == 1
    assert await tasks(harness) == []


# Plain language


async def test_the_agent_creates_a_watch_from_a_plain_language_request(
    harness: AgentHarness, notes: Path
) -> None:
    gate_asked: list[str] = []

    async def gate(*args: object) -> Decision:
        gate_asked.append("asked")
        return Block("no")

    harness.agent.gate = gate
    harness.provider.add(
        CallTool(
            "create_watch",
            {"folder": "notes", "interval_seconds": 600, "prompt": "summarise what changed"},
            id="w1",
        ),
        "Watching notes/ every 10 minutes.",
    )

    result = await harness.client.send("watch notes every 10 minutes and summarise what changed")

    assert result.error is None
    assert gate_asked == []  # Task Tools are not gated: the Agent creates it and says so
    [task] = await tasks(harness)
    assert (task.kind, task.prompt) == ("watch", "summarise what changed")
    assert task.trigger == {"folder": "notes", "interval": 600, "tz": "Pacific/Auckland"}
    view = await harness.client.get_thread(result.thread_id)
    [tool_result] = [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]
    assert not tool_result.is_error
    assert "folder notes every 10m" in tool_result.text  # what the Agent reports back
    assert "2026-01-01 21:10 NZDT" in tool_result.text  # when it first looks


async def test_the_agent_is_told_to_ask_for_a_missing_interval_and_the_tool_refuses_without_one(
    harness: AgentHarness, notes: Path
) -> None:
    harness.provider.add(
        # The model guesses nothing: it is refused, so it asks the person instead
        CallTool("create_watch", {"folder": "notes", "prompt": "summarise"}, id="w1"),
        "How often should I check notes/?",
        CallTool(
            "create_watch",
            {"folder": "notes", "prompt": "summarise", "interval_seconds": 1800},
            id="w2",
        ),
        "Watching notes/ every 30 minutes.",
    )

    asked = await harness.client.send("watch notes and summarise changes")

    assert asked.text.endswith("How often should I check notes/?")
    assert await tasks(harness) == []  # nothing was created without an interval
    view = await harness.client.get_thread(asked.thread_id)
    [refused] = [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]
    assert refused.is_error and "Ask them" in refused.text

    await harness.client.send("every 30 minutes", asked.thread_id)

    [task] = await tasks(harness)
    assert task.trigger["interval"] == 1800
    # What the model reads: it must ask rather than guess
    spec = next(t for t in harness.provider.calls[0][1].tools if t.name == "create_watch")
    assert "ask" in spec.description.lower() and "do not guess" in spec.description.lower()


@pytest.mark.parametrize(
    "request_text, arguments, complaint",
    [
        (
            "watch it every minute",
            {"prompt": "x", "folder": "notes", "interval_seconds": "often"},
            "number of seconds",
        ),
        (
            "watch it every 0.5 seconds",
            {"prompt": "x", "folder": "notes", "interval_seconds": 0.5},
            "at least",
        ),
        (
            "watch it every minute",
            {"prompt": "x", "interval_seconds": 60},
            "either folder or url",
        ),
        (
            "watch it every minute",
            {"prompt": "x", "folder": "notes", "url": "http://a/", "interval_seconds": 60},
            "either",
        ),
        (
            "watch it every minute",
            {"prompt": "x", "folder": "../..", "interval_seconds": 60},
            "outside the workspace",
        ),
        (
            "watch it every minute",
            {"prompt": " ", "folder": "notes", "interval_seconds": 60},
            "prompt",
        ),
    ],
)
async def test_bad_watch_requests_come_back_as_errors_and_store_nothing(
    harness: AgentHarness,
    notes: Path,
    request_text: str,
    arguments: dict[str, object],
    complaint: str,
) -> None:
    harness.provider.add(CallTool("create_watch", arguments, id="w1"), "Sorry.")

    result = await harness.client.send(request_text)

    view = await harness.client.get_thread(result.thread_id)
    [tool_result] = [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]
    assert tool_result.is_error and complaint in tool_result.text
    assert await tasks(harness) == []


async def test_slash_watch_makes_the_same_watch_as_the_plain_language_request(
    harness: AgentHarness, notes: Path, page: Page
) -> None:
    harness.provider.add(
        CallTool(
            "create_watch",
            {"folder": "notes", "interval_seconds": 600, "prompt": "summarise changes"},
            id="w1",
        ),
        CallTool(
            "create_watch",
            {"url": page.url, "interval_seconds": 5400, "prompt": "tell me what is new"},
            id="w2",
        ),
        "done",
    )
    await harness.client.send("watch notes every 10 minutes and the page every 1h30m")
    spoken = await tasks(harness)
    for task in spoken:
        await harness.client.cancel_task(task.id)

    folder = await harness.cli("send", "/watch notes 10m summarise changes")
    url = await harness.cli("send", f"/watch {page.url} 1h30m tell me what is new")

    assert folder.code == 0 and url.code == 0
    assert "Created #3 watch: folder notes every 10m, next check 2026-01-01 21:10 NZDT" in (
        folder.stdout
    )
    typed = await tasks(harness)
    assert [(t.kind, t.prompt, t.trigger, t.next_due_at) for t in typed] == [
        (t.kind, t.prompt, t.trigger, t.next_due_at) for t in spoken
    ]


@pytest.mark.parametrize(
    "command",
    [
        "/watch",
        "/watch notes",
        "/watch notes 5m",
        "/watch notes summarise changes",  # no interval: never guessed
        "/watch notes soon summarise changes",
        "/watch notes 0s summarise changes",
    ],
)
async def test_slash_watch_usage_errors_exit_2_and_create_nothing(
    harness: AgentHarness, notes: Path, command: str
) -> None:
    result = await harness.cli("send", command)

    assert result.code == 2
    assert (
        result.stderr.startswith("error:") and "<folder or http(s) URL> <how often" in result.stderr
    )
    assert await tasks(harness) == []


# Listing and cancelling


async def test_watches_are_listed_and_cancelled_like_other_tasks(
    harness: AgentHarness, notes: Path, page: Page
) -> None:
    harness.provider.add("never used")
    await harness.cli("send", "/watch notes 10m summarise changes")
    await harness.cli("send", f"/watch {page.url} 2h tell me")
    await harness.cli("send", "/timer 30m do Y")

    listing = (await harness.cli("send", "/list")).stdout
    assert "#1 watch: folder notes every 10m, next check 2026-01-01 21:10 NZDT" in listing
    assert f"#2 watch: url {page.url} every 2h, next check 2026-01-01 23:00 NZDT" in listing
    assert "| summarise changes" in listing and "#3 timer" in listing

    cancelled = await harness.cli("send", "/cancel 1")
    assert cancelled.code == 0 and "Cancelled #1 watch" in cancelled.stdout
    write(notes, "b.txt", "bravo")
    await poll(harness, 600)
    await poll(harness, 600)
    assert await run_threads(harness) == []  # the cancelled Watch no longer looks
    assert [t.id for t in await tasks(harness)] == [2, 3]


async def test_watches_are_listed_and_cancelled_in_plain_language(
    harness: AgentHarness, notes: Path
) -> None:
    await harness.client.create_watch("react", 600, folder="notes")
    harness.provider.add(
        CallTool("list_tasks", {}, id="l1"),
        CallTool("cancel_task", {"id": 1}, id="c1"),
        "Stopped watching notes.",
    )

    result = await harness.client.send("what are you watching? stop it")

    assert result.error is None
    view = await harness.client.get_thread(result.thread_id)
    listed, cancelled = [
        m.message for m in view.messages if isinstance(m.message, ToolResultMessage)
    ]
    assert "#1 watch: folder notes every 10m" in listed.text
    assert cancelled.text.startswith("Cancelled: #1 watch")
    assert await tasks(harness) == []
