"""A Thread on screen: history (Tool calls collapsed inline), a live streamed reply, and the
box to reply in.

Seams for later tickets:
- `handle_event` is where Thread-scoped events are turned into widgets (Approval prompts,
  #7: `ApprovalPrompt` takes the focus and carries the answer keys).
- `submit` is where typed text goes; `/commands` are handed to `PukumahiApp.run_command` first.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, ClassVar

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Input, Markdown, Static

from pukumahi.client import AgentError, NotFound
from pukumahi.data.storage import Approval, ApprovalAnswer
from pukumahi.harness.events import (
    APPROVAL_REQUESTED,
    APPROVAL_RESOLVED,
    MESSAGE_OUT,
    MESSAGE_RECEIVED,
    REPLY_DELTA,
    REPLY_FAILED,
    REPLY_STARTED,
    TOOL_FINISHED,
    TOOL_STARTED,
    Event,
)
from pukumahi.harness.messages import ToolResultMessage, UserMessage
from pukumahi.harness.wire import approval_from_dict
from pukumahi.tui.approval import ApprovalPrompt
from pukumahi.tui.render import ToolCallView, message_widgets

if TYPE_CHECKING:
    from pukumahi.tui.app import PukumahiApp

LIVE = "live-reply"


class ThreadScreen(Screen[None]):
    DEFAULT_CSS = """
    ThreadScreen #history { padding: 0 1; }
    ThreadScreen .message { margin: 1 0 0 0; }
    ThreadScreen .user { color: $accent; }
    ThreadScreen .error { color: $error; margin: 1 0 0 0; }
    ThreadScreen .note { color: $text-muted; margin: 1 0 0 0; }
    ThreadScreen #live-reply { margin: 1 0 0 0; color: $text-muted; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "back", "Inbox")]

    def __init__(self, thread_id: str | None) -> None:
        super().__init__()
        self.thread_id = thread_id  # None: a new Thread, created by the first message
        self._sending = False
        self.leaving = False  # on its way off the screen (back, archived, deleted)
        self._early: list[Event] = []  # events for a Thread we are still creating
        self._rendered: set[int] = set()  # ids of stored messages already on screen
        self._streamed = ""  # reply text received so far
        self._prompts: dict[int, ApprovalPrompt] = {}  # pending Approvals on screen, by id
        self._resolved: set[int] = set()  # answered before their prompt could be shown
        self._syncing = asyncio.Lock()
        self._composed = asyncio.Event()  # the widgets exist; events may arrive before that

    @property
    def pukumahi(self) -> PukumahiApp:
        from pukumahi.tui.app import PukumahiApp

        assert isinstance(self.app, PukumahiApp)
        return self.app

    def compose(self) -> ComposeResult:
        yield Static(f"Thread {self.thread_id or '(new)'}", id="title")
        yield VerticalScroll(id="history")
        yield Input(placeholder="Reply…  (escape: back to the Inbox)", id="reply")
        yield Footer()

    async def on_mount(self) -> None:
        self._composed.set()
        self.query_one(Input).focus()
        if self.thread_id is not None:
            await self.sync()
            await self.refresh_approvals()
            await self.mark_read()

    # Events

    def claims(self, event: Event) -> bool:
        """Is the event about the Thread on screen (or the one being created)?"""
        if self.thread_id is None:
            return self._sending and event.thread_id is not None
        return event.thread_id == self.thread_id

    async def handle_event(self, event: Event) -> None:
        await self._composed.wait()
        if self.leaving:
            return
        if self.thread_id is None:
            self._early.append(event)  # replayed once the first message has named the Thread
            return
        if event.type == REPLY_STARTED:
            self._streamed = ""
            await self._show_live("…")
        elif event.type == REPLY_DELTA:
            self._streamed += event.data["text"]
            await self._show_live(self._streamed)
        elif event.type == TOOL_STARTED:
            await self._show_live(f"running {event.data['name']}…")
        elif event.type == TOOL_FINISHED:
            await self.sync()  # the Tool call and its result are stored now
        elif event.type == REPLY_FAILED:
            await self._clear_live()
            await self._add(Static(f"error: {event.data['error']}", markup=False, classes="error"))
        elif event.type == MESSAGE_RECEIVED:
            await self.sync()
        elif event.type == APPROVAL_REQUESTED:
            await self._clear_live()  # the Run is parked: the prompt says what it waits for
            await self.show_approval(approval_from_dict(event.data["approval"]))
        elif event.type == APPROVAL_RESOLVED:
            approval = approval_from_dict(event.data["approval"])
            await self.hide_approval(approval.id)
            if approval.state == "dropped":
                await self.sync()  # the Thread notes why
        elif event.type == MESSAGE_OUT and event.data["kind"] == "approval":
            await self.mark_read()  # the prompt is on screen
        elif event.type == MESSAGE_OUT:
            await self.sync()
            await self._clear_live()  # the reply is complete (late deltas may have re-shown it)
            await self.mark_read()  # it is on screen, so it is read

    async def _show_live(self, text: str) -> None:
        live = self.query(f"#{LIVE}")
        if live:
            live.first(Static).update(text)
        else:
            await self._add(Static(text, markup=False, id=LIVE))

    async def _clear_live(self) -> None:
        self._streamed = ""
        await self.query(f"#{LIVE}").remove()

    # History

    async def sync(self) -> None:
        """Show stored messages not on screen yet."""
        if self.thread_id is None:
            return
        await self._composed.wait()
        async with self._syncing:
            try:
                view = await self.pukumahi.client.get_thread(self.thread_id)
            except NotFound:
                return  # deleted meanwhile; the `thread.deleted` event takes us off the screen
            results = {
                m.message.tool_call_id: m.message
                for m in view.messages
                if isinstance(m.message, ToolResultMessage)
            }
            for stored in view.messages:
                if stored.id in self._rendered:
                    continue
                self._rendered.add(stored.id)
                if not isinstance(stored.message, UserMessage):
                    await self._clear_live()  # the stored reply replaces the streamed text
                for widget in message_widgets(stored.message, results):
                    await self._add(widget)

    async def show_note(self, text: str) -> None:
        """Show text that is not part of the Thread (a command's output)."""
        await self._composed.wait()
        await self._add(Static(text, markup=False, classes="note"))

    # Approvals

    async def refresh_approvals(self) -> None:
        """Show the Approvals this Thread is waiting on (asked while the screen was not open)."""
        if self.thread_id is not None:
            for approval in await self.pukumahi.client.list_approvals(self.thread_id):
                await self.show_approval(approval)

    async def show_approval(self, approval: Approval) -> None:
        if approval.id in self._prompts or approval.id in self._resolved:
            return
        prompt = ApprovalPrompt(approval)
        self._prompts[approval.id] = prompt
        await self._add(prompt)
        prompt.focus()

    async def hide_approval(self, approval_id: int) -> None:
        self._resolved.add(approval_id)
        prompt = self._prompts.pop(approval_id, None)
        if prompt is not None:
            await prompt.remove()
        if not self._prompts:
            self.query_one(Input).focus()

    async def answer_approval(self, approval: Approval, answer: ApprovalAnswer) -> None:
        """The person pressed a key on a prompt."""
        try:
            await self.pukumahi.client.answer_approval(approval.id, answer)
        except AgentError as exc:
            self.notify(str(exc), title="Not answered", severity="error", markup=False)
            return
        await self.hide_approval(approval.id)

    async def _add(self, widget: Static | Markdown | ToolCallView) -> None:
        history = self.query_one("#history", VerticalScroll)
        live = self.query(f"#{LIVE}")
        # Stored messages always go above the live reply.
        if live and widget.id != LIVE:
            await history.mount(widget, before=live.first())
        else:
            await history.mount(widget)
        history.scroll_end(animate=False)

    async def mark_read(self) -> None:
        if self.thread_id is not None and not self.leaving:
            try:
                await self.pukumahi.client.mark_read(self.thread_id)
            except NotFound:
                return
            await self.pukumahi.inbox.refresh_threads()

    # Replying

    @on(Input.Submitted)
    async def on_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        if text:
            event.input.value = ""
            await self.submit(text)

    async def submit(self, text: str) -> None:
        """Run the text if it is a Slash command, else send it to this Thread (starting it if
        new)."""
        if await self.pukumahi.run_command(text, self.thread_id):
            await self.sync()  # e.g. `/retry` queued new work
            return
        self._sending = self.thread_id is None
        try:
            sent = await self.pukumahi.client.send_message(text, self.thread_id)
        except AgentError as exc:
            self._sending = False
            self.notify(str(exc), title="Not sent", severity="error", markup=False)
            return
        if self.thread_id is None:
            self.thread_id = sent.thread_id
            self.query_one("#title", Static).update(f"Thread {self.thread_id}")
            early, self._early, self._sending = self._early, [], False
            await self.sync()
            for event in early:
                if event.thread_id == self.thread_id:
                    await self.handle_event(event)
        else:
            await self.sync()

    def leave(self) -> None:
        """Go back to the Inbox (once, however many reasons arrive)."""
        if not self.leaving:
            self.leaving = True
            self.app.pop_screen()  # not awaited: this may run on the screen's own message loop

    async def action_back(self) -> None:
        self.leave()
