"""Agent core: owns the storage, provider, clock, event bus, the single worker on Work in
and the client API server."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from aiohttp import web

from pukumahi.config import AgentConfig
from pukumahi.data.memory import Memory, MemoryView
from pukumahi.data.storage import (
    Firing,
    OutMessage,
    Storage,
    StoredMessage,
    Task,
    ThreadNotFound,
    ThreadSummary,
    WorkItem,
)
from pukumahi.events import (
    MESSAGE_RECEIVED,
    REPLY_DELTA,
    REPLY_DONE,
    REPLY_FAILED,
    REPLY_STARTED,
    TASK_FIRED,
    THREAD_ARCHIVED,
    THREAD_DELETED,
    TOOL_FINISHED,
    TOOL_STARTED,
    Event,
    EventBus,
)
from pukumahi.harness.clock import Clock
from pukumahi.harness.loop import ModelChoice, run_agent_loop
from pukumahi.harness.messages import Message, ToolCall, ToolResultMessage
from pukumahi.harness.provider import Provider, TextDelta
from pukumahi.harness.tools import Allow, Decision, Tool, ToolRegistry
from pukumahi.runner.memory_tools import memory_tools
from pukumahi.runner.task_tools import task_tools
from pukumahi.runner.thread_tools import thread_tools
from pukumahi.runner.tools import workspace_tools
from pukumahi.scheduler import Scheduler
from pukumahi.wire import ThreadView, out_message_event

log = logging.getLogger(__name__)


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
        host: str = "127.0.0.1",
        port: int = 0,
    ) -> None:
        self.storage = storage
        self.provider = provider
        self.clock = clock
        self.workspace = workspace
        self.config = config  # called before every model call (live reload swaps it)
        if memory_dir.resolve().is_relative_to(workspace.resolve()):
            raise ValueError(f"the Memory folder {memory_dir} must be outside the workspace")
        self.memory = Memory(memory_dir)
        # Owns Tasks; `timezone` is the local zone Schedules are read in.
        self.scheduler = Scheduler(storage, clock, timezone, self._task_fired)
        # Tools the model can call (Memory, Task and Thread tools are not gated by Permissions
        # except `delete_thread`).
        self.tools = ToolRegistry(
            [
                *workspace_tools(workspace),
                *memory_tools(self.memory),
                *task_tools(self.scheduler),
                *thread_tools(self),
            ]
        )
        # Asked before every call to a gated Tool. #7 replaces it with the Permission check.
        self.gate: Callable[[WorkItem, ToolCall, Tool], Awaitable[Decision]] = _allow_all
        self.events = EventBus()
        self._host = host
        self._port = port
        self._wake = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None
        self._runner: web.AppRunner | None = None

    # Lifecycle

    async def start(self) -> None:
        from pukumahi.api import build_app

        self.workspace.mkdir(parents=True, exist_ok=True)
        self._runner = web.AppRunner(build_app(self))
        await self._runner.setup()
        site = web.TCPSite(self._runner, self._host, self._port)
        await site.start()
        self._port = self._runner.addresses[0][1]
        self._worker = asyncio.create_task(self._work_forever(), name="agent-worker")
        self._wake.set()  # pick up work left pending by an earlier run
        self.scheduler.start()

    async def stop(self) -> None:
        await self.scheduler.stop()
        self.events.close()  # ends open event streams so the server can shut down
        if self._runner is not None:
            await self._runner.cleanup()
        if self._worker is not None:
            self._worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._worker
        await self.storage.close()

    @property
    def port(self) -> int:
        return self._port

    @property
    def url(self) -> str:
        return f"http://{self._host}:{self._port}"

    # Operations (the client API calls these)

    async def send_message(self, thread_id: str | None, text: str) -> StoredMessage:
        """Store the person's message (new Thread if `thread_id` is None) and queue the reply.
        Raises `ThreadNotFound`."""
        stored = await self.storage.submit_chat(thread_id, text, self.clock.now())
        self._wake.set()
        self.events.publish(Event(MESSAGE_RECEIVED, stored.thread_id, {"message_id": stored.id}))
        return stored

    async def list_threads(self) -> list[ThreadSummary]:
        """The Inbox: Threads by latest activity, with unread marks."""
        return await self.storage.list_threads()

    async def mark_read(self, thread_id: str) -> None:
        """Raises `ThreadNotFound`."""
        await self.storage.mark_thread_read(thread_id)

    async def archive_thread(self, thread_id: str) -> None:
        """Hide the Thread from the Inbox. Raises `ThreadNotFound`."""
        await self.storage.archive_thread(thread_id)
        self.events.publish(Event(THREAD_ARCHIVED, thread_id))

    async def delete_thread(self, thread_id: str) -> None:
        """Remove the Thread. A reply being written to it is dropped. Raises `ThreadNotFound`."""
        await self.storage.delete_thread(thread_id)
        self.events.publish(Event(THREAD_DELETED, thread_id))

    async def undelivered_out(self) -> list[OutMessage]:
        """Messages out no CLI has acknowledged yet, in production order."""
        return await self.storage.list_undelivered_out()

    async def acknowledge(self, ids: Sequence[int]) -> None:
        """A CLI confirms it received these Messages out; they are delivered for everyone."""
        await self.storage.ack_out(ids, self.clock.now())

    async def send_out(self, thread_id: str, kind: str, payload: dict[str, Any]) -> OutMessage:
        """Produce a Message out: queue it for delivery, make the Thread unread, and push it
        to every open CLI. Every way the Agent reaches the person goes through here.
        Raises `ThreadNotFound`."""
        out = await self.storage.enqueue_out(thread_id, kind, payload, self.clock.now())
        self.events.publish(out_message_event(out))
        return out

    async def list_tasks(self) -> list[Task]:
        """The active Tasks."""
        return await self.scheduler.list_tasks()

    async def create_schedule(self, cron: str, prompt: str) -> Task:
        """Raises `TaskError`."""
        return await self.scheduler.create_schedule(cron, prompt)

    async def create_timer(
        self, prompt: str, *, in_seconds: float | None = None, at: str | None = None
    ) -> Task:
        """Raises `TaskError`."""
        return await self.scheduler.create_timer(prompt, in_seconds=in_seconds, at=at)

    async def cancel_task(self, task_id: int) -> Task:
        """Raises `TaskNotFound`, `TaskNotActive`."""
        return await self.scheduler.cancel_task(task_id)

    def _task_fired(self, firing: Firing) -> None:
        """A Task fired: its Run is queued as Work in and its Thread is in the Inbox."""
        self._wake.set()
        self.events.publish(
            Event(
                TASK_FIRED, firing.thread_id, {"task_id": firing.task_id, "run_id": firing.run_id}
            )
        )

    async def get_thread(self, thread_id: str) -> ThreadView:
        """Raises `ThreadNotFound`."""
        thread = await self.storage.get_thread(thread_id)
        if thread is None:
            raise ThreadNotFound(thread_id)
        return ThreadView(thread, await self.storage.list_messages(thread_id))

    async def read_memory(self) -> MemoryView:
        return await self.memory.view()

    async def remember(self, fact: str, topic: str | None = None) -> str:
        """Raises `MemoryRejected`."""
        return await self.memory.remember(fact, topic)

    async def forget(self, fact: str) -> str:
        """Raises `MemoryRejected`."""
        return await self.memory.forget(fact)

    # Worker: one item of Work in at a time, in arrival order

    async def _work_forever(self) -> None:
        while True:
            item = await self.storage.claim_next_work(self.clock.now())
            if item is None:
                await self._wake.wait()
                self._wake.clear()
                continue
            await self._handle(item)

    async def _handle(self, item: WorkItem) -> None:
        try:
            reply = await self._chat(item)
            await self.storage.complete_work(item.id, self.clock.now())
            await self.send_out(item.thread_id, "message", {"message_id": reply.id})
        except ThreadNotFound:
            # Deleted while the Agent was answering (e.g. "delete this thread"): nothing is
            # left to answer into, and its Work in went with it.
            self._publish_reply_done(item, None)
            return
        except Exception as exc:
            log.exception("work item %s failed", item.id)
            await self.storage.fail_work(item.id, str(exc), self.clock.now())
            self.events.publish(
                Event(
                    REPLY_FAILED,
                    item.thread_id,
                    {"in_reply_to": item.message_id, "error": str(exc)},
                )
            )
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

    async def _chat(self, item: WorkItem) -> StoredMessage:
        """Answer the Thread: run the agent loop over its history, storing every step, and
        return the final reply."""
        history = await self.storage.list_messages(item.thread_id)
        run = _ChatRun(self, item)
        self.events.publish(Event(REPLY_STARTED, item.thread_id, run.in_reply_to))

        async def gate(call: ToolCall, tool: Tool) -> Decision:
            return await self.gate(item, call, tool)

        def settings() -> ModelChoice:
            config = self.config()
            # The Memory index is rebuilt on every model call, so it is in view from the first
            # turn of every Thread and follows what `remember`/`forget` change mid-Run.
            return ModelChoice(
                config.model,
                f"{config.system_prompt}\n\n{self.memory.prompt_section()}\n\n"
                f"{self._time_section()}\n\n{_current_thread_section(item.thread_id)}",
            )

        await run_agent_loop(
            self.provider,
            settings,
            self.tools,
            gate,
            [m.message for m in history],
            run,
        )
        assert run.last_assistant is not None
        return run.last_assistant

    def _time_section(self) -> str:
        """Tells the model the time, which it cannot know; Tasks are created against it."""
        now = self.scheduler.now_local()
        zone = self.scheduler.zone_name
        return f"# Time\nThe current local time is {now:%A %Y-%m-%d %H:%M} ({zone})."


def _current_thread_section(thread_id: str) -> str:
    return (
        "# Current Thread\n\n"
        f"You are replying in Thread `{thread_id}`. Use this ID for `archive_thread` and "
        "`delete_thread` when the person means this Thread."
    )


async def _allow_all(item: WorkItem, call: ToolCall, tool: Tool) -> Decision:
    return Allow()


class _ChatRun:
    """Persists the loop's steps and publishes them as events for one chat item."""

    def __init__(self, agent: Agent, item: WorkItem) -> None:
        self._agent = agent
        self._thread_id = item.thread_id
        self.in_reply_to = {"in_reply_to": item.message_id}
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
        self._agent.events.publish(Event(type, self._thread_id, {**self.in_reply_to, **data}))
