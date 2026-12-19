"""Agent core: owns the storage, provider, clock, event bus and the single worker on Work in.
The pieces it wires together are `Scheduler` (Tasks), `Approvals` (the Permission gate) and
`Outbox` (Messages out). The client API is served by `api.ApiServer`, which wraps an Agent."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pukumahi.data.memory import Memory
from pukumahi.data.storage import (
    Approval,
    Firing,
    Storage,
    StoredMessage,
    ThreadNotFound,
    ThreadSummary,
    WorkItem,
)
from pukumahi.harness.agent_config import AgentConfig
from pukumahi.harness.approvals import Approvals
from pukumahi.harness.clock import Clock
from pukumahi.harness.events import (
    MESSAGE_RECEIVED,
    REPLY_DELTA,
    REPLY_DONE,
    REPLY_FAILED,
    REPLY_RETRYING,
    REPLY_STARTED,
    TASK_FIRED,
    THREAD_ARCHIVED,
    THREAD_DELETED,
    TOOL_FINISHED,
    TOOL_STARTED,
    Event,
    EventBus,
)
from pukumahi.harness.intervals import stated_intervals
from pukumahi.harness.loop import ModelChoice, ModelError, run_agent_loop
from pukumahi.harness.messages import (
    AssistantMessage,
    Message,
    TextBlock,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)
from pukumahi.harness.outbox import Outbox
from pukumahi.harness.permissions import Permissions
from pukumahi.harness.prompt import system_prompt
from pukumahi.harness.provider import Provider, TextDelta
from pukumahi.harness.scheduler import Scheduler
from pukumahi.harness.tool_user import ToolUser
from pukumahi.harness.tools import Decision, RunEnded, RunParked, Tool, ToolRegistry
from pukumahi.harness.wire import SentMessage, ThreadView
from pukumahi.runner.memory_tools import memory_tools
from pukumahi.runner.task_tools import task_tools
from pukumahi.runner.thread_tools import thread_tools
from pukumahi.runner.tools import workspace_tools

log = logging.getLogger(__name__)

# Failing work is tried 3 times in all. After a failed attempt the work waits this long (seconds,
# on the Agent's clock) before the next one; the third failure moves it to the dead letter.
RETRY_WAITS = (10.0, 60.0)
MAX_ATTEMPTS = len(RETRY_WAITS) + 1


class ApprovalPending(Exception):
    """The Thread's Run is parked on an Approval; a new message would land in the middle of
    it, so the person must answer the Approval first."""

    def __init__(self, thread_id: str, approval_id: int) -> None:
        super().__init__(
            f"this Thread is waiting for your Approval ({approval_id}); answer it first"
        )
        self.thread_id = thread_id
        self.approval_id = approval_id


class Agent:
    """Usage: `await agent.start()` ... `await agent.stop()`. `stop` also closes the storage."""

    def __init__(
        self,
        *,
        storage: Storage,
        provider: Provider,
        clock: Clock,
        workspace: Path,
        memory_dir: Path,
        config: Callable[[], AgentConfig],
        timezone: ZoneInfo,
        permissions_path: Path,
        tool_user: ToolUser,
    ) -> None:
        self.storage = storage
        self.provider = provider
        self.clock = clock
        self.workspace = workspace
        self.config = config  # called before every model call (live reload swaps it)
        if memory_dir.resolve().is_relative_to(workspace.resolve()):
            raise ValueError(f"the Memory folder {memory_dir} must be outside the workspace")
        self.memory = Memory(memory_dir)
        self.events = EventBus()
        self._wake = asyncio.Event()
        self.outbox = Outbox(storage, self.events, clock)
        # Owns Tasks; `timezone` is the local zone Schedules are read in.
        self.scheduler = Scheduler(storage, clock, timezone, self._task_fired, workspace)
        self.permissions = Permissions(permissions_path, workspace)
        self.approvals = Approvals(
            storage, self.events, clock, self.outbox, self.permissions, self._wake.set
        )
        # Tools the model can call (Memory, Task and Thread tools are not gated by Permissions
        # except `delete_thread`).
        self._stated_intervals: set[float] = set()  # what the person said, for the current Run
        self.tools = ToolRegistry(
            [
                *workspace_tools(workspace, tool_user),
                *memory_tools(self.memory),
                *task_tools(self.scheduler, lambda: self._stated_intervals),
                *thread_tools(self),
            ]
        )
        # Asked before every call to a gated Tool: allow it by a Permission, or park the Run
        # on an Approval. Tests may replace it.
        self.gate: Callable[[WorkItem, ToolCall, Tool], Awaitable[Decision]] = self.approvals.gate
        self._worker: asyncio.Task[None] | None = None

    # Lifecycle

    async def start(self) -> None:
        self.workspace.mkdir(parents=True, exist_ok=True)
        await self._resume_interrupted()
        self._worker = asyncio.create_task(self._work_forever(), name="agent-worker")
        self.scheduler.start()

    async def stop(self) -> None:
        await self.scheduler.stop()
        self.events.close()  # ends open event streams
        if self._worker is not None:
            self._worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._worker
        await self.storage.close()

    # Operations the client API and the Thread Tools share (the rest of the API goes straight
    # to `storage`, `scheduler`, `memory`, `approvals` and `outbox`)

    async def send_message(self, thread_id: str | None, text: str) -> StoredMessage:
        """Store the person's message (new Thread if `thread_id` is None) and queue the reply.
        Raises `ThreadNotFound`, and `ApprovalPending` while the Thread waits for an Approval."""
        if thread_id is not None and (waiting := await self.storage.list_approvals(thread_id)):
            raise ApprovalPending(thread_id, waiting[0].id)
        stored = await self.storage.submit_chat(thread_id, text, self.clock.now())
        self._wake.set()
        self.events.publish(Event(MESSAGE_RECEIVED, stored.thread_id, {"message_id": stored.id}))
        return stored

    async def retry_thread(self, thread_id: str) -> SentMessage:
        """Run a failed Thread's work again, behind whatever is already queued. The reply
        arrives like any other (`SentMessage.message_id` is the message being answered).
        Raises `ThreadNotFound`, and `ThreadNotFailed` if the Thread is not failed."""
        item = await self.storage.retry_failed(thread_id, self.clock.now())
        self._wake.set()
        return SentMessage(item.thread_id, item.message_id)

    async def list_threads(self) -> list[ThreadSummary]:
        """The Inbox: Threads by latest activity, with unread marks."""
        return await self.storage.list_threads()

    async def archive_thread(self, thread_id: str) -> None:
        """Hide the Thread from the Inbox. Raises `ThreadNotFound`."""
        await self.storage.archive_thread(thread_id)
        self.events.publish(Event(THREAD_ARCHIVED, thread_id))

    async def delete_thread(self, thread_id: str) -> None:
        """Remove the Thread. A reply being written to it is dropped. Raises `ThreadNotFound`."""
        await self.storage.delete_thread(thread_id)
        self.events.publish(Event(THREAD_DELETED, thread_id))

    async def get_thread(self, thread_id: str) -> ThreadView:
        """Raises `ThreadNotFound`."""
        thread = await self.storage.get_thread(thread_id)
        if thread is None:
            raise ThreadNotFound(thread_id)
        return ThreadView(thread, await self.storage.list_messages(thread_id))

    async def _task_fired(self, firing: Firing) -> None:
        """A Task fired: its Thread is in the Inbox and its Run is queued as Work in, or (a Task
        that asks first) waits on the Approval posted in the Thread, which replaced the ones
        the Task still had pending."""
        self._wake.set()
        self.events.publish(
            Event(
                TASK_FIRED, firing.thread_id, {"task_id": firing.task_id, "run_id": firing.run_id}
            )
        )
        for dropped in firing.dropped:
            await self.approvals.settle(dropped)
        if firing.approval is not None:
            await self.approvals.announce(firing.approval)

    async def _start_approved_run(self, approval: Approval) -> None:
        """The person answered the Approval a Run waits on: approved, the Run is queued; denied,
        it ends here and the Thread says so."""
        now = self.clock.now()
        if approval.state == "denied":
            note = AssistantMessage((TextBlock("This run was denied, so it never started."),))
            await self.storage.append_message(approval.thread_id, note, now)
            self._publish_reply_failed(approval.thread_id, approval.message_id, "run denied")
        elif await self.storage.enqueue_run(approval.thread_id, approval.message_id, now):
            self._wake.set()

    # Worker: one item of Work in at a time, in arrival order

    async def _resume_interrupted(self) -> None:
        """Work a stopped Agent left running goes back to the front of Work in. It continues
        from its stored steps (see `_chat`) and the person is told."""
        for item in await self.storage.requeue_interrupted(self.clock.now()):
            await self.outbox.send(item.thread_id, "resumed", {"message_id": item.message_id})

    async def _work_forever(self) -> None:
        while True:
            self._wake.clear()  # before claiming, so work submitted from now on is not missed
            item = await self.storage.claim_next_work(self.clock.now())
            if item is None:
                await self._wait_for_work()
                continue
            await self._handle(item)

    async def _wait_for_work(self) -> None:
        """Idle until new work is submitted or the retry wait of a failed item is over."""
        waits: list[asyncio.Future[Any]] = [asyncio.ensure_future(self._wake.wait())]
        due = await self.storage.next_retry_at()
        if due is not None:
            waits.append(asyncio.ensure_future(self._sleep_until(due)))
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()
            await asyncio.gather(*waits, return_exceptions=True)

    async def _sleep_until(self, moment: datetime) -> None:
        # No await between reading the clock and sleeping on it: time cannot move in between.
        delay = (moment - self.clock.now()).total_seconds()
        if delay > 0:
            await self.clock.sleep(delay)

    async def _handle(self, item: WorkItem) -> None:
        try:
            if item.kind == "approval" and await self._starts_a_run(item):
                await self.storage.complete_work(item.id, self.clock.now())
                return
            reply = await self._chat(item)
            await self.storage.complete_work(item.id, self.clock.now())
            await self.outbox.send(item.thread_id, "message", {"message_id": reply.id})
        except ThreadNotFound:
            # Deleted while the Agent was answering (e.g. "delete this thread"): nothing is
            # left to answer into, and its Work in went with it.
            self._publish_reply_done(item, None)
            return
        except RunParked:
            # Waiting for an Approval: out of Work in until the answer queues the resumption.
            await self.storage.complete_work(item.id, self.clock.now())
            return
        except RunEnded as ended:
            await self.storage.complete_work(item.id, self.clock.now())
            self._publish_reply_failed(item.thread_id, item.message_id, str(ended))
            return
        except Exception as exc:
            log.warning(
                "work item %s failed (attempt %s): %s",
                item.id,
                item.attempts,
                exc,
                exc_info=not isinstance(exc, ModelError),
            )
            await self._attempt_failed(item, str(exc))
            return
        self._publish_reply_done(item, reply.id)

    def _publish_reply_done(self, item: WorkItem, message_id: int | None) -> None:
        self.events.publish(
            Event(
                REPLY_DONE,
                item.thread_id,
                {"in_reply_to": item.message_id, "message_id": message_id},
            )
        )

    async def _starts_a_run(self, item: WorkItem) -> bool:
        """Handle an answered Approval that is for a Run's start, not a Tool call: queue the
        Run (approved) or end it (denied). False: it is a Tool call's, and the Thread's Run
        goes on as usual."""
        assert item.approval_id is not None
        approval = await self.storage.get_approval(item.approval_id)
        assert approval is not None
        if approval.kind != "run":
            return False
        await self._start_approved_run(approval)
        return True

    def _publish_reply_failed(self, thread_id: str, in_reply_to: int, error: str) -> None:
        self.events.publish(
            Event(REPLY_FAILED, thread_id, {"in_reply_to": in_reply_to, "error": error})
        )

    async def _attempt_failed(self, item: WorkItem, error: str) -> None:
        """Wait and try again, or after the last attempt move the work to the dead letter."""
        now = self.clock.now()
        if item.attempts < MAX_ATTEMPTS:
            wait = RETRY_WAITS[item.attempts - 1]
            await self.storage.retry_work(item.id, error, now + timedelta(seconds=wait), now)
            self.events.publish(
                Event(
                    REPLY_RETRYING,
                    item.thread_id,
                    {
                        "in_reply_to": item.message_id,
                        "error": error,
                        "attempt": item.attempts,
                        "retry_in": wait,
                    },
                )
            )
            return
        await self.storage.fail_work(item.id, error, now)
        await self.outbox.send(
            item.thread_id,
            "failed",
            {"message_id": item.message_id, "error": error, "attempts": item.attempts},
        )
        self._publish_reply_failed(item.thread_id, item.message_id, error)

    async def _chat(self, item: WorkItem) -> StoredMessage:
        """Answer the Thread: run the agent loop over its history, storing every step, and
        return the final reply. Stored steps are the loop's state, so a retried or resumed
        item continues where the earlier attempt stopped."""
        history = await self.storage.list_messages(item.thread_id)
        if (answer := _final_reply_after(history, item.message_id)) is not None:
            return answer  # stored just before the attempt was cut off; only completing is left
        run = _ChatRun(self, item)
        self.events.publish(Event(REPLY_STARTED, item.thread_id, run.event_data))
        self._stated_intervals = set().union(
            *map(stated_intervals, _request_words(history, item.message_id))
        )

        async def gate(call: ToolCall, tool: Tool) -> Decision:
            return await self.gate(item, call, tool)

        def settings() -> ModelChoice:
            config = self.config()
            # The Memory index is rebuilt on every model call, so it is in view from the first
            # turn of every Thread and follows what `remember`/`forget` change mid-Run.
            prompt = system_prompt(
                config.system_prompt,
                self.memory.prompt_section(),
                self.scheduler.now_local(),
                self.scheduler.zone_name,
                item.thread_id,
            )
            return ModelChoice(config.model, prompt)

        try:
            await run_agent_loop(
                self.provider,
                settings,
                self.tools,
                gate,
                [m.message for m in history],
                run,
            )
        finally:
            self._stated_intervals = set()
        assert run.last_assistant is not None
        return run.last_assistant


def _request_words(history: list[StoredMessage], message_id: int) -> list[str]:
    """What the person wrote to ask for the work being answered: their messages up to
    `message_id`, back to the last Watch created in the Thread (that request was answered; what
    they said then does not carry over to the next one). An answer to a clarifying question
    ("which folder?") is part of the request, so it is read with what came before it."""
    created = {
        m.message.tool_call_id
        for m in history
        if isinstance(m.message, ToolResultMessage)
        and m.message.tool_name == "create_watch"
        and not m.message.is_error
    }
    words: list[str] = []
    for stored in reversed([m for m in history if m.id <= message_id]):
        message = stored.message
        if isinstance(message, AssistantMessage) and any(
            c.id in created for c in message.tool_calls
        ):
            break
        if isinstance(message, UserMessage):
            words.append(message.text)
    return words[::-1]


def _final_reply_after(history: list[StoredMessage], message_id: int) -> StoredMessage | None:
    """The model's final reply to the person's message `message_id`, if one is stored already
    (it asked for no Tools, and the person has not said anything since)."""
    for stored in history:
        if stored.id <= message_id:
            continue
        message = stored.message
        if isinstance(message, UserMessage):
            return None
        if isinstance(message, AssistantMessage) and not message.tool_calls:
            return stored
    return None


class _ChatRun:
    """Persists the loop's steps and publishes them as events for one chat item."""

    def __init__(self, agent: Agent, item: WorkItem) -> None:
        self._agent = agent
        self._thread_id = item.thread_id
        self.event_data = {"in_reply_to": item.message_id}
        self.last_assistant: StoredMessage | None = None

    async def message(self, message: Message) -> None:
        stored = await self._agent.storage.append_message(
            self._thread_id, message, self._agent.clock.now()
        )
        if not isinstance(message, ToolResultMessage):
            self.last_assistant = stored

    async def text_delta(self, delta: TextDelta) -> None:
        self._publish(REPLY_DELTA, {"text": delta.text})

    async def tool_started(self, call: ToolCall) -> None:
        self._publish(
            TOOL_STARTED, {"call_id": call.id, "name": call.name, "arguments": call.arguments}
        )

    async def tool_finished(self, call: ToolCall, result: ToolResultMessage) -> None:
        self._publish(
            TOOL_FINISHED,
            {
                "call_id": call.id,
                "name": call.name,
                "text": result.text,
                "is_error": result.is_error,
            },
        )

    def _publish(self, type: str, data: dict[str, Any]) -> None:
        self._agent.events.publish(Event(type, self._thread_id, {**self.event_data, **data}))
