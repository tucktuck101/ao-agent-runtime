"""Agent core: owns the storage, provider, clock, event bus, the single worker on Work in
and the client API server."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from aiohttp import web

from pukumahi.config import AgentConfig
from pukumahi.data.memory import Memory, MemoryView
from pukumahi.data.storage import (
    Approval,
    ApprovalAnswer,
    ApprovalNotFound,
    ApprovalNotPending,
    Firing,
    OutMessage,
    Storage,
    StoredMessage,
    Task,
    ThreadNotFailed,
    ThreadNotFound,
    ThreadSummary,
    WorkItem,
)
from pukumahi.events import (
    APPROVAL_REQUESTED,
    APPROVAL_RESOLVED,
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
from pukumahi.harness.clock import Clock
from pukumahi.harness.loop import ModelChoice, ModelError, run_agent_loop
from pukumahi.harness.messages import (
    AssistantMessage,
    Message,
    TextBlock,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)
from pukumahi.harness.provider import Provider, TextDelta, ToolSpec
from pukumahi.harness.tools import (
    Allow,
    Block,
    Decision,
    Park,
    RunEnded,
    RunParked,
    Tool,
    ToolError,
    ToolOutput,
    ToolRegistry,
)
from pukumahi.permissions import Allowed, Ask, Permissions, Refused, Rule
from pukumahi.runner.memory_tools import memory_tools
from pukumahi.runner.task_tools import task_tools
from pukumahi.runner.thread_tools import thread_tools
from pukumahi.runner.tools import workspace_tools
from pukumahi.scheduler import Scheduler
from pukumahi.wire import (
    SentMessage,
    ThreadView,
    approval_event,
    out_message_event,
    retry_queued_text,
)

log = logging.getLogger(__name__)

# Failing work is tried 3 times in all. After a failed attempt the work waits this long (seconds,
# on the Agent's clock) before the next one; the third failure moves it to the dead letter.
RETRY_WAITS = (10.0, 60.0)
MAX_ATTEMPTS = len(RETRY_WAITS) + 1

# Resumes the Run behind an answered Approval of a kind other than `tool` (see
# `Agent.approval_handlers`).
ApprovalHandler = Callable[[WorkItem, Approval], Awaitable[None]]


class ApprovalPending(Exception):
    """The Thread is waiting for an Approval; the person must answer it before sending more."""

    def __init__(self, thread_id: str, approval_id: int) -> None:
        super().__init__(
            f"this Thread is waiting for your Approval ({approval_id}); answer it first"
        )
        self.thread_id = thread_id
        self.approval_id = approval_id


class AlwaysAllowUnavailable(Exception):
    """ "Always allow" was chosen for an Approval that cannot become a Permission."""

    def __init__(self, approval_id: int) -> None:
        super().__init__(f"approval {approval_id} cannot be always allowed; approve it once")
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
        self.scheduler = Scheduler(storage, clock, timezone, self._task_fired, workspace)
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
        self.tools.register(self._retry_thread_tool())
        self.permissions = Permissions(permissions_path, workspace)
        # Asked before every call to a gated Tool: allow it by a Permission, or park the Run
        # on an Approval. Tests may replace it.
        self.gate: Callable[[WorkItem, ToolCall, Tool], Awaitable[Decision]] = self.permission_gate
        # How a Run resumes after an Approval of this `kind` is answered (`tool` is built in).
        # `run`: the Approval a Task that asks first posts before each Run.
        self.approval_handlers: dict[str, ApprovalHandler] = {"run": self._start_approved_run}
        self._answering = asyncio.Lock()
        self.events = EventBus()
        self._host = host
        self._port = port
        self._wake = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None
        self._runner: web.AppRunner | None = None

    def _retry_thread_tool(self) -> Tool:
        """The plain-language form of `/retry`: the model runs a failed Thread again."""

        async def execute(arguments: dict[str, Any]) -> ToolOutput:
            thread_id = arguments.get("thread_id")
            if not isinstance(thread_id, str):
                raise ToolError("thread_id must be a string")
            try:
                await self.retry_thread(thread_id)
            except (ThreadNotFound, ThreadNotFailed) as exc:
                raise ToolError(str(exc)) from exc
            return ToolOutput(retry_queued_text(thread_id))

        return Tool(
            ToolSpec(
                "retry_thread",
                "Run a failed Thread again, e.g. when the person asks to retry it.",
                {
                    "type": "object",
                    "properties": {"thread_id": {"type": "string", "description": "Thread ID"}},
                    "required": ["thread_id"],
                },
            ),
            execute,
            gated=False,
        )

    # Lifecycle

    async def start(self) -> None:
        from pukumahi.api import build_app

        self.workspace.mkdir(parents=True, exist_ok=True)
        self._runner = web.AppRunner(build_app(self))
        await self._runner.setup()
        site = web.TCPSite(self._runner, self._host, self._port)
        await site.start()
        self._port = self._runner.addresses[0][1]
        await self._resume_interrupted()
        self._worker = asyncio.create_task(self._work_forever(), name="agent-worker")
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
        Raises `ThreadNotFound`, `ApprovalPending`."""
        if thread_id is not None:
            for approval in await self.storage.list_approvals(thread_id):
                if approval.kind == "tool":
                    raise ApprovalPending(thread_id, approval.id)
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

    # Approvals

    async def list_approvals(self, thread_id: str | None = None) -> list[Approval]:
        """Pending Approvals, oldest first (of one Thread, or all)."""
        return await self.storage.list_approvals(thread_id)

    async def post_approval(
        self,
        thread_id: str,
        kind: str,
        message_id: int,
        subject: dict[str, Any],
        call_id: str | None = None,
    ) -> Approval:
        """Ask the person to approve a step in the Thread: store it pending, show it inline to
        any CLI on the Thread and send it to the Inbox with a Notification. The caller parks
        the Run until `answer_approval` queues its resumption. `subject["summary"]` is the
        one line the Notification shows. Raises `ThreadNotFound`."""
        approval = await self.storage.create_approval(
            thread_id, kind, message_id, call_id, subject, self.clock.now()
        )
        await self._announce_approval(approval)
        return approval

    async def _announce_approval(self, approval: Approval) -> None:
        self.events.publish(approval_event(APPROVAL_REQUESTED, approval))
        summary = approval.subject.get("summary", "")
        await self.send_out(
            approval.thread_id, "approval", {"approval_id": approval.id, "summary": summary}
        )

    async def answer_approval(self, approval_id: int, answer: ApprovalAnswer) -> Approval:
        """The person's answer. `always` first adds the Permission to `permissions.yaml`. The
        Run resumes through Work in (`deny`: it ends). Raises `ApprovalNotFound`,
        `ApprovalNotPending`, `AlwaysAllowUnavailable`, `PermissionsError`."""
        async with self._answering:
            approval = await self.storage.get_approval(approval_id)
            if approval is None:
                raise ApprovalNotFound(approval_id)
            if approval.state != "pending":
                raise ApprovalNotPending(approval_id, approval.state)
            if answer == "always":
                rule = approval.subject.get("always_rule")
                if rule is None:
                    raise AlwaysAllowUnavailable(approval_id)
                await asyncio.to_thread(self.permissions.append, Rule(**rule))
            approval = await self.storage.answer_approval(approval_id, answer, self.clock.now())
        self._wake.set()
        await self._settle(approval)
        return approval

    async def drop_approval(self, approval_id: int, note: str) -> Approval:
        """Withdraw a pending Approval nobody answered (a newer one replaces it): nothing
        resumes, and `note` is added to its Thread so the person sees what happened.
        Raises `ApprovalNotFound`, `ApprovalNotPending`."""
        async with self._answering:
            approval = await self.storage.drop_approval(approval_id, self.clock.now())
            await self.storage.append_message(
                approval.thread_id, AssistantMessage((TextBlock(note),)), self.clock.now()
            )
        await self._settle(approval)
        return approval

    async def _settle(self, approval: Approval) -> None:
        """An Approval is no longer pending: tell the CLIs, and stop replaying its Notification."""
        self.events.publish(approval_event(APPROVAL_RESOLVED, approval))
        stale = [
            out.id
            for out in await self.storage.list_undelivered_out()
            if out.kind == "approval" and out.payload["approval_id"] == approval.id
        ]
        await self.storage.ack_out(stale, self.clock.now())

    async def permission_gate(self, item: WorkItem, call: ToolCall, tool: Tool) -> Decision:
        """Allow a call a Permission covers; otherwise park it on an Approval (asking once
        per call: after a restart or a resume the same Approval is found again)."""
        asked = await self.storage.find_tool_approval(item.thread_id, item.message_id, call.id)
        if asked is not None:
            if asked.state == "pending":
                return Park(asked.id)
            if asked.state == "approved":
                return Allow()
            return Block(
                f"Denied by the operator: {asked.subject['summary']}. The Run ended.",
                end_run=True,
            )
        verdict = self.permissions.check(call)
        if isinstance(verdict, Allowed):
            return Allow()
        if isinstance(verdict, Refused):
            return Block(verdict.reason)
        assert isinstance(verdict, Ask)
        subject = {
            "tool": call.name,
            "arguments": call.arguments,
            "summary": verdict.summary,
            "always_rule": verdict.always.to_dict() if verdict.always else None,
        }
        approval = await self.post_approval(
            item.thread_id, "tool", item.message_id, subject, call.id
        )
        return Park(approval.id)

    async def list_tasks(self) -> list[Task]:
        """The active Tasks."""
        return await self.scheduler.list_tasks()

    async def create_schedule(
        self, cron: str, prompt: str, *, ask_before_run: bool = False, skip_if_pending: bool = False
    ) -> Task:
        """Raises `TaskError`."""
        return await self.scheduler.create_schedule(
            cron, prompt, ask_before_run=ask_before_run, skip_if_pending=skip_if_pending
        )

    async def create_timer(
        self,
        prompt: str,
        *,
        in_seconds: float | None = None,
        at: str | None = None,
        ask_before_run: bool = False,
        skip_if_pending: bool = False,
    ) -> Task:
        """Raises `TaskError`."""
        return await self.scheduler.create_timer(
            prompt,
            in_seconds=in_seconds,
            at=at,
            ask_before_run=ask_before_run,
            skip_if_pending=skip_if_pending,
        )

    async def create_watch(
        self,
        prompt: str,
        interval_seconds: float,
        *,
        folder: str | None = None,
        url: str | None = None,
        ask_before_run: bool = False,
        skip_if_pending: bool = False,
    ) -> Task:
        """Raises `TaskError`."""
        return await self.scheduler.create_watch(
            prompt,
            interval_seconds,
            folder=folder,
            url=url,
            ask_before_run=ask_before_run,
            skip_if_pending=skip_if_pending,
        )

    async def cancel_task(self, task_id: int) -> Task:
        """Raises `TaskNotFound`, `TaskNotActive`."""
        return await self.scheduler.cancel_task(task_id)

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
            await self._settle(dropped)
        if firing.approval is not None:
            await self._announce_approval(firing.approval)

    async def _start_approved_run(self, item: WorkItem, approval: Approval) -> None:
        """The person answered the Approval a Run waits on: approved, the Run is queued; denied,
        it ends here and the Thread says so."""
        now = self.clock.now()
        if approval.state == "denied":
            note = AssistantMessage((TextBlock("This run was denied, so it never started."),))
            await self.storage.append_message(approval.thread_id, note, now)
            self.events.publish(
                Event(
                    REPLY_FAILED,
                    approval.thread_id,
                    {"in_reply_to": approval.message_id, "error": "run denied"},
                )
            )
        elif await self.storage.enqueue_run(approval.thread_id, approval.message_id, now):
            self._wake.set()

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

    async def _resume_interrupted(self) -> None:
        """Work a stopped Agent left running goes back to the front of Work in. It continues
        from its stored steps (see `_chat`) and the person is told."""
        for item in await self.storage.requeue_interrupted(self.clock.now()):
            await self.send_out(item.thread_id, "resumed", {"message_id": item.message_id})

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
            if item.kind == "approval" and await self._resume_other(item):
                return
            reply = await self._chat(item)
            await self.storage.complete_work(item.id, self.clock.now())
            await self.send_out(item.thread_id, "message", {"message_id": reply.id})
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
            self.events.publish(
                Event(
                    REPLY_FAILED,
                    item.thread_id,
                    {"in_reply_to": item.message_id, "error": str(ended)},
                )
            )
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

    async def _resume_other(self, item: WorkItem) -> bool:
        """Hand an answered Approval that is not a Tool call's to its handler. False: it is a
        Tool call's, and the Thread's Run goes on as usual."""
        assert item.approval_id is not None
        approval = await self.storage.get_approval(item.approval_id)
        assert approval is not None
        if approval.kind == "tool":
            return False
        handler = self.approval_handlers[approval.kind]
        try:
            await handler(item, approval)
        except Exception as exc:
            log.warning("work item %s failed (attempt %s): %s", item.id, item.attempts, exc)
            await self._attempt_failed(item, str(exc))
        else:
            await self.storage.complete_work(item.id, self.clock.now())
        return True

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
        await self.send_out(
            item.thread_id,
            "failed",
            {"message_id": item.message_id, "error": error, "attempts": item.attempts},
        )
        self.events.publish(
            Event(REPLY_FAILED, item.thread_id, {"in_reply_to": item.message_id, "error": error})
        )

    async def _chat(self, item: WorkItem) -> StoredMessage:
        """Answer the Thread: run the agent loop over its history, storing every step, and
        return the final reply. Stored steps are the loop's state, so a retried or resumed
        item continues where the earlier attempt stopped."""
        history = await self.storage.list_messages(item.thread_id)
        if (answer := _final_reply_after(history, item.message_id)) is not None:
            return answer  # stored just before the attempt was cut off; only completing is left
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


def _current_thread_section(thread_id: str) -> str:
    return (
        "# Current Thread\n\n"
        f"You are replying in Thread `{thread_id}`. Use this ID for `archive_thread` and "
        "`delete_thread` when the person means this Thread."
    )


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
