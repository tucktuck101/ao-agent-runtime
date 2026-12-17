"""The Textual app: owns the client, the live event stream and the screens.

    InboxScreen (base)  <-  ThreadScreen (pushed on top, one at a time)

Everything the Agent sends arrives through one worker (`listen`) that subscribes to the event
stream with replay, hands each event to `handle_event`, and acknowledges Messages out once
handled. `handle_event` is the single place that decides what an event does to the screens;
later tickets add their event types there.
"""

from __future__ import annotations

import asyncio

from textual import work
from textual.app import App

from pukumahi.client import AgentClient, AgentError
from pukumahi.events import MESSAGE_OUT, MESSAGE_RECEIVED, TASK_FIRED, Event
from pukumahi.tui.inbox import InboxScreen
from pukumahi.tui.render import preview
from pukumahi.tui.thread import ThreadScreen


class PukumahiApp(App[None]):
    TITLE = "Pukumahi"

    def __init__(self, url: str, *, reconnect_delay: float = 1.0) -> None:
        super().__init__()
        self._url = url
        self._reconnect_delay = reconnect_delay
        self._client: AgentClient | None = None
        self.inbox = InboxScreen()
        self._notified: set[int] = set()  # Messages out already announced (replay after reconnect)

    @property
    def client(self) -> AgentClient:
        assert self._client is not None, "the app is not mounted"
        return self._client

    @property
    def open_thread(self) -> ThreadScreen | None:
        """The Thread being read, if one is on screen."""
        screen = self.screen
        return screen if isinstance(screen, ThreadScreen) else None

    # Lifecycle

    async def on_mount(self) -> None:
        self._client = AgentClient(self._url)
        await self.push_screen(self.inbox)
        self.listen()

    async def on_unmount(self) -> None:
        if self._client is not None:
            await self._client.close()

    # Navigation

    async def open_thread_screen(self, thread_id: str | None) -> None:
        """Open a Thread, or a blank one (`None`) whose first message starts it."""
        await self.push_screen(ThreadScreen(thread_id))

    # The live stream

    @work(exclusive=True, group="events")
    async def listen(self) -> None:
        unreachable_announced = False
        while True:
            try:
                async with self.client.events(replay=True) as events:
                    unreachable_announced = False
                    await self.refresh_views()  # catch up on whatever happened while away
                    async for event in events:
                        await self.handle_event(event)
            except AgentError as exc:
                if not unreachable_announced:
                    self.notify(str(exc), title="Agent unreachable", severity="warning")
                    unreachable_announced = True
            except Exception:
                if self.is_running:
                    raise
                return  # the app is closing and its screens are already gone
            await asyncio.sleep(self._reconnect_delay)

    async def refresh_views(self) -> None:
        await self.inbox.refresh_threads()
        thread = self.open_thread
        if thread is not None:
            await thread.sync()
            await thread.refresh_approvals()

    async def handle_event(self, event: Event) -> None:
        thread = self.open_thread
        claimed = thread is not None and thread.claims(event)
        if thread is not None and claimed:
            await thread.handle_event(event)
        if event.type in (MESSAGE_OUT, MESSAGE_RECEIVED, TASK_FIRED):
            await self.inbox.refresh_threads()
        if event.type == MESSAGE_OUT:
            if not claimed and event.data["id"] not in self._notified:
                self._announce(event)
            self._notified.add(event.data["id"])
            await self.client.ack([event.data["id"]])  # handled: any CLI's ack delivers it

    def _announce(self, event: Event) -> None:
        """A Notification: the Agent has a new message, or needs an Approval, in a Thread that
        is not on screen."""
        match event.data["kind"]:
            case "approval":
                self.notify(event.data["summary"], title="Approval needed", markup=False)
            case "failed":
                self.notify(
                    f"Failed after {event.data['attempts']} attempts: {event.data['error']}",
                    title="Thread failed",
                    severity="error",
                    markup=False,
                )
            case "resumed":
                self.notify(
                    "The Agent restarted mid-run and picked this work up again.",
                    title="Run resumed",
                    markup=False,
                )
            case _:
                summary = self.inbox.summary(event.thread_id)
                text = preview(summary.last_message.message) if summary else "(open the Inbox)"
                self.notify(text, title="New message", markup=False)
