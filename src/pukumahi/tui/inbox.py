"""The Inbox: Threads by latest activity, unread ones marked."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, ClassVar

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import Screen
from textual.widgets import Footer, Label, ListItem, ListView, Static

from pukumahi.data.storage import ThreadSummary
from pukumahi.tui.render import clip, clock_time, preview

if TYPE_CHECKING:
    from pukumahi.tui.app import PukumahiApp

UNREAD_MARK = "●"
FAILED_PREFIX = "[failed] "


class ThreadRow(ListItem):
    """One Thread in the Inbox."""

    def __init__(self, summary: ThreadSummary) -> None:
        mark = UNREAD_MARK if summary.unread else " "
        text = clip(preview(summary.last_message.message), 70)
        if summary.thread.failed:
            text = FAILED_PREFIX + text
        when = clock_time(summary.thread.updated_at)
        self.label = Label(f"{mark} {text}  [{when}]", markup=False)
        super().__init__(self.label, classes="unread" if summary.unread else "")
        self.thread_id = summary.thread.id


class InboxScreen(Screen[None]):
    DEFAULT_CSS = """
    InboxScreen ThreadRow.unread { text-style: bold; }
    InboxScreen #empty { margin: 1 2; color: $text-muted; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("n", "new_thread", "New thread"),
        Binding("q", "app.quit", "Quit"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._summaries: dict[str, ThreadSummary] = {}
        self._refreshing = asyncio.Lock()
        self.threads = ListView(id="threads")
        self._empty = Static("No threads yet. Press n to start one.", id="empty")
        self._loaded = False
        self._composed = asyncio.Event()  # the widgets exist; events may arrive before that

    @property
    def pukumahi(self) -> PukumahiApp:
        from pukumahi.tui.app import PukumahiApp

        assert isinstance(self.app, PukumahiApp)
        return self.app

    def compose(self) -> ComposeResult:
        yield Static("Inbox", id="title")
        yield self.threads
        yield self._empty
        yield Footer()

    @property
    def rows(self) -> list[ThreadRow]:
        return [row for row in self.threads.children if isinstance(row, ThreadRow)]

    def summary(self, thread_id: str | None) -> ThreadSummary | None:
        return self._summaries.get(thread_id) if thread_id else None

    def on_mount(self) -> None:
        self._composed.set()

    async def on_screen_resume(self) -> None:
        await self.refresh_threads()  # e.g. back from a Thread that was just read

    async def refresh_threads(self) -> None:
        """Reload the Inbox from the Agent, keeping the highlighted Thread highlighted."""
        await self._composed.wait()
        async with self._refreshing:
            summaries = await self.pukumahi.client.list_threads()
            if self._loaded and list(self._summaries.values()) == summaries:
                return  # nothing changed: leave the list (and the cursor) alone
            self._loaded = True
            self._summaries = {s.thread.id: s for s in summaries}
            threads = self.threads
            highlighted = threads.highlighted_child
            keep = highlighted.thread_id if isinstance(highlighted, ThreadRow) else None
            await threads.clear()
            await threads.extend(ThreadRow(s) for s in summaries)
            ids = [s.thread.id for s in summaries]
            threads.index = ids.index(keep) if keep in ids else (0 if ids else None)
            self._empty.display = not summaries

    @on(ListView.Selected)
    async def open_selected(self, event: ListView.Selected) -> None:
        if isinstance(event.item, ThreadRow):
            await self.pukumahi.open_thread_screen(event.item.thread_id)

    async def action_new_thread(self) -> None:
        await self.pukumahi.open_thread_screen(None)
