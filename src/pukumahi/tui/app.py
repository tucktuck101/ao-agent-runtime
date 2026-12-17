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
from pukumahi.harness.events import (
    MESSAGE_OUT,
    MESSAGE_RECEIVED,
    TASK_FIRED,
    THREAD_ARCHIVED,
    THREAD_DELETED,
    Event,
)
from pukumahi.harness.messages import preview
from pukumahi.slash import OpenThread, SlashContext, SlashError, ToInbox, parse_slash, run_slash
from pukumahi.tui.inbox import InboxScreen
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
        """Open a Thread, or a blank one (`None`) whose first message starts it. A Thread
        already on screen is replaced, so the Inbox stays one step back."""
        current = self.open_thread
        if current is None:
            await self.push_screen(ThreadScreen(thread_id))
        else:
            current.leaving = True  # its screen is replaced, not popped
            # Not awaited: we may be running on the replaced screen's own message loop.
            self.switch_screen(ThreadScreen(thread_id))

    # Slash commands

    async def run_command(self, text: str, thread_id: str | None) -> bool:
        """Run `text` if it is a Slash command and show the outcome; False if it is an
        ordinary message. `thread_id` is the Thread the command acts on (the open or the
        selected one)."""
        screen = self.screen
        try:
            command = parse_slash(text)
            if command is None:
                return False
            outcome = await run_slash(
                SlashContext(self.client, thread_id, interactive=True), command
            )
        except (SlashError, AgentError) as exc:
            self.notify(str(exc), title="Command failed", severity="error", markup=False)
            return True
        navigate = outcome.navigate
        if isinstance(navigate, OpenThread):
            await self.open_thread_screen(navigate.thread_id)  # `/open`'s transcript is for `send`
            return True
        if isinstance(navigate, ToInbox):
            thread = self.open_thread
            if thread is not None:
                thread.leave()
            self.notify(outcome.text, title=f"/{command.name}", markup=False)
        elif outcome.text and isinstance(screen, ThreadScreen | InboxScreen):
            await screen.show_note(outcome.text)
        return True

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
        if event.type in (
            MESSAGE_OUT,
            MESSAGE_RECEIVED,
            TASK_FIRED,
            THREAD_ARCHIVED,
            THREAD_DELETED,
        ):
            await self.inbox.refresh_threads()
        if (
            event.type == THREAD_DELETED
            and thread is not None
            and thread.thread_id == event.thread_id
        ):
            if not thread.leaving:
                self.notify("This Thread was deleted.", title="Thread deleted", markup=False)
            thread.leave()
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
