"""The storage interface: the only way the rest of the Agent reaches persistent state.

Narrow on purpose (spec: "SQLite can be replaced later"). It grows one operation at a time as
tickets need them: Tasks, Runs, Approvals and Messages out arrive with their tickets. Nothing
outside the implementation (`data/sqlite.py`) may import `sqlite3`; ruff enforces it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol, get_args

from pukumahi.harness.messages import Message


class ThreadNotFound(Exception):
    def __init__(self, thread_id: str) -> None:
        super().__init__(f"no such thread: {thread_id}")
        self.thread_id = thread_id


class ApprovalNotFound(Exception):
    def __init__(self, approval_id: int) -> None:
        super().__init__(f"no such approval: {approval_id}")
        self.approval_id = approval_id


class ApprovalNotPending(Exception):
    """The Approval was already answered (or dropped)."""

    def __init__(self, approval_id: int, state: str) -> None:
        super().__init__(f"approval {approval_id} was already answered ({state})")
        self.approval_id = approval_id
        self.state = state


class ThreadNotFailed(Exception):
    def __init__(self, thread_id: str) -> None:
        super().__init__(f"thread {thread_id} has not failed")
        self.thread_id = thread_id


@dataclass(frozen=True)
class Thread:
    id: str
    created_at: datetime
    updated_at: datetime  # latest activity; the Inbox sorts on it
    failed: bool = False  # its latest work is in the dead letter (retry it with `retry_failed`)


@dataclass(frozen=True)
class StoredMessage:
    id: int  # increasing in the order messages were stored
    thread_id: str
    message: Message
    created_at: datetime


@dataclass(frozen=True)
class ThreadSummary:
    """A Thread as the Inbox lists it."""

    thread: Thread
    unread: bool  # the Agent produced something here that has not been marked read
    last_message: StoredMessage


# What a Message out is: `message` (the Agent replied: `{"message_id"}`), `failed` (the work was
# dead-lettered: `{"message_id", "error", "attempts"}`), `resumed` (a restart interrupted the
# work and it is being picked up again: `{"message_id"}`), `approval` (a Run waits for the
# person: `{"approval_id", "summary"}`).
OutKind = Literal["message", "failed", "resumed", "approval"]


@dataclass(frozen=True)
class OutMessage:
    """One entry of Messages out: something the Agent produced for the person.

    `id` increases in production order. `kind` says what it is; `payload` is JSON describing it.
    """

    id: int
    thread_id: str
    kind: OutKind
    payload: dict[str, Any]
    created_at: datetime


ApprovalKind = Literal["tool", "run"]
ApprovalState = Literal["pending", "approved", "denied", "dropped"]
ApprovalAnswer = Literal["once", "always", "always_pattern", "deny"]
APPROVAL_ANSWERS: tuple[ApprovalAnswer, ...] = get_args(ApprovalAnswer)


@dataclass(frozen=True)
class Approval:
    """A request in a Thread for the person to approve or deny a step before the Agent goes on.

    `kind` says what is being asked: `tool` (a Tool call; `call_id` names it) or, for
    "ask before each run", `run` (a Run that has not started yet). `subject` is JSON
    describing the step for the person; a `tool` subject is `{tool, arguments, summary,
    always_rule, always_pattern_rule}` (the rules `always` and `always_pattern` would add; None
    when not offered). While `pending` the step is parked. Answering `once`, `always` or
    `always_pattern` makes it `approved`, `deny` makes it `denied`; either queues the Run's
    resumption as Work in.
    `dropped` is a pending Approval that was replaced before it was answered.
    `message_id` is the person's message (or Task prompt) the Run answers.
    """

    id: int
    thread_id: str
    kind: ApprovalKind
    state: ApprovalState
    answer: ApprovalAnswer | None
    message_id: int
    call_id: str | None
    subject: dict[str, Any]
    created_at: datetime
    answered_at: datetime | None


# A Task is a standing instruction the Agent carries out on its own (`schedule`: recurring,
# `timer`: once, `watch`: whenever a folder or URL has changed since its last poll). `trigger`
# is the kind's JSON settings, always with the `tz` name the times are shown in;
# `next_due_at` is when the Scheduler must look at it next (None once it has nothing left to do).
TaskKind = Literal["schedule", "timer", "watch"]
TaskStatus = Literal["active", "done", "cancelled"]


class TaskNotFound(Exception):
    def __init__(self, task_id: int) -> None:
        super().__init__(f"no such task: {task_id}")
        self.task_id = task_id


class TaskNotActive(Exception):
    def __init__(self, task_id: int, status: str) -> None:
        super().__init__(f"task {task_id} is already {status}")
        self.task_id = task_id


@dataclass(frozen=True)
class RunOptions:
    """How the Runs of a Task start (set when the Task is created).

    `ask_before_run`: every Run waits in its Thread for the person's Approval before it
    starts. At the next firing, an Approval (that one, or a Tool call's) an earlier Run is still
    waiting on is dropped and replaced by the new Run; `skip_if_pending` keeps it and skips the
    new firing instead."""

    ask_before_run: bool = False
    skip_if_pending: bool = False


PLAIN_RUNS = RunOptions()  # Runs start straight away


@dataclass(frozen=True)
class Task:
    id: int
    kind: TaskKind
    prompt: str  # what the Agent is told at every Run
    status: TaskStatus
    trigger: dict[str, Any]
    next_due_at: datetime | None
    created_at: datetime
    last_run_at: datetime | None
    run_count: int
    # What a Watch saw at its last poll (empty before the first one, which is only a baseline).
    # Stored with the Task but not sent to clients.
    state: dict[str, Any] = field(default_factory=dict)
    options: RunOptions = PLAIN_RUNS

    @property
    def ask_before_run(self) -> bool:
        return self.options.ask_before_run

    @property
    def skip_if_pending(self) -> bool:
        return self.options.skip_if_pending


@dataclass(frozen=True)
class Firing:
    """One Run: a firing of a Task, with the new Thread it started."""

    run_id: int
    task_id: int
    thread_id: str
    # Set when the Task asks first: the Approval the Run waits on (no work is queued until it
    # is approved), and the older ones of this Task it replaced.
    approval: Approval | None = None
    dropped: tuple[Approval, ...] = ()


# `chat`: answer a person's message. `run`: carry out a Task's firing; the Thread holds the
# Task's prompt as its first message and the item is handled exactly like a chat.
WorkKind = Literal["chat", "run", "approval"]


@dataclass(frozen=True)
class WorkItem:
    """One entry of Work in. `chat`: answer the Thread (the person's message is already stored).
    `approval`: an Approval was answered (`approval_id`); resume the Run that was parked on it."""

    id: int
    kind: WorkKind
    thread_id: str
    message_id: int  # the person's message to answer
    attempts: int
    approval_id: int | None = None


class Storage(Protocol):
    async def close(self) -> None: ...

    # Threads and messages
    async def get_thread(self, thread_id: str) -> Thread | None: ...

    async def list_messages(self, thread_id: str) -> list[StoredMessage]:
        """All messages of the Thread in the order they were stored."""
        ...

    async def append_message(
        self, thread_id: str, message: Message, now: datetime
    ) -> StoredMessage: ...

    async def list_threads(self) -> list[ThreadSummary]:
        """Every Thread that is not archived, newest activity first (ties: the one with the
        later message first)."""
        ...

    async def archive_thread(self, thread_id: str) -> None:
        """Hide the Thread from `list_threads` (it stays readable by id) until the person
        next sends a message in it (`submit_chat`). Idempotent. Raises `ThreadNotFound`."""
        ...

    async def delete_thread(self, thread_id: str) -> None:
        """Remove the Thread with its messages, pending Work in and Messages out.
        Raises `ThreadNotFound`."""
        ...

    async def mark_thread_read(self, thread_id: str) -> None:
        """Mark everything produced so far in the Thread as read. Raises `ThreadNotFound`."""
        ...

    # Messages out
    async def enqueue_out(
        self, thread_id: str, kind: OutKind, payload: dict[str, Any], now: datetime
    ) -> OutMessage:
        """Append to Messages out (undelivered) and make the Thread unread.
        Raises `ThreadNotFound`."""
        ...

    async def list_undelivered_out(self) -> list[OutMessage]:
        """Undelivered Messages out in production order."""
        ...

    async def ack_out(self, ids: Sequence[int], now: datetime) -> None:
        """Mark Messages out delivered. Unknown or already delivered ids are ignored."""
        ...

    # Approvals
    async def create_approval(
        self,
        thread_id: str,
        kind: ApprovalKind,
        message_id: int,
        call_id: str | None,
        subject: dict[str, Any],
        now: datetime,
    ) -> Approval:
        """Record a pending Approval. Raises `ThreadNotFound`."""
        ...

    async def get_approval(self, approval_id: int) -> Approval | None: ...

    async def find_tool_approval(
        self, thread_id: str, message_id: int, call_id: str
    ) -> Approval | None:
        """The latest Approval asked for this Tool call of the Run answering `message_id`, in
        any state."""
        ...

    async def list_approvals(
        self, thread_id: str | None = None, *, pending_only: bool = True
    ) -> list[Approval]:
        """Approvals in the order they were asked (of one Thread, or all)."""
        ...

    async def answer_approval(
        self, approval_id: int, answer: ApprovalAnswer, now: datetime
    ) -> Approval:
        """Atomically record the answer and queue an `approval` work item that resumes the
        Run. Raises `ApprovalNotFound`, `ApprovalNotPending`."""
        ...

    async def drop_approval(self, approval_id: int, now: datetime) -> Approval:
        """Mark a pending Approval dropped; nothing resumes. Raises `ApprovalNotFound`,
        `ApprovalNotPending`."""
        ...

    # Tasks and Runs
    async def create_task(
        self,
        kind: TaskKind,
        prompt: str,
        trigger: dict[str, Any],
        next_due_at: datetime,
        now: datetime,
        options: RunOptions = PLAIN_RUNS,
    ) -> Task: ...

    async def get_task(self, task_id: int) -> Task | None: ...

    async def list_tasks(self) -> list[Task]:
        """The active Tasks, oldest first."""
        ...

    async def cancel_task(self, task_id: int) -> Task:
        """Raises `TaskNotFound`, or `TaskNotActive` if it already finished or was cancelled."""
        ...

    async def due_tasks(self, now: datetime) -> list[Task]:
        """Active Tasks whose `next_due_at` has passed, earliest first."""
        ...

    async def next_due_at(self) -> datetime | None:
        """When the earliest active Task is next due."""
        ...

    async def fire_task(
        self,
        task: Task,
        now: datetime,
        next_due_at: datetime | None,
        *,
        state: dict[str, Any] | None = None,
        prompt: str | None = None,
        replace_note: str = "",
    ) -> Firing | None:
        """Atomically start a Run of `task` (as read by `due_tasks`): new Thread whose first
        message is `prompt` (default: the Task's prompt), a `run` work item, and the Task moved
        on to `next_due_at` (None: done), storing `state` if given.
        A Task that asks first gets a pending `run` Approval in the new Thread instead of the
        work item (`enqueue_run` queues it once approved). If an Approval of an earlier Run of
        this Task (to start, or for a Tool call) is still pending it is dropped, with
        `replace_note` added to its Thread (after an error result for the Tool call, so the Run
        ends cleanly), or, when the Task keeps and skips, left alone: nothing starts, the Task
        just moves on, and None is returned.
        Also returns None, changing nothing, if the Task was cancelled or already fired since
        it was read, so a firing can never happen twice."""
        ...

    async def enqueue_run(self, thread_id: str, message_id: int, now: datetime) -> bool:
        """Queue the `run` work for a Run whose Approval was given. False (nothing queued) if
        that Run's work was queued already, so a repeated hand-off cannot start it twice."""
        ...

    async def reschedule_task(
        self, task: Task, next_due_at: datetime, state: dict[str, Any] | None = None
    ) -> bool:
        """A due Task was looked at and nothing needs to run: move it on to `next_due_at`,
        storing `state` if given. False, changing nothing, if the Task was cancelled or moved
        on since it was read."""
        ...

    # Work in
    async def submit_chat(self, thread_id: str | None, text: str, now: datetime) -> StoredMessage:
        """Atomically store the person's message (creating the Thread if `thread_id` is None;
        an archived Thread is restored to the Inbox) and enqueue a `chat` work item.
        Raises `ThreadNotFound`."""
        ...

    async def claim_next_work(self, now: datetime) -> WorkItem | None:
        """Take the next pending item that is due and mark it running, or return None.

        Order: items put back by `requeue_interrupted` first, then oldest first. An item
        waiting for a retry (`retry_work`) is skipped until its time has come, and so is a
        `chat` or `run` item of a Thread whose Run waits for an Approval, or is about to continue
        after one was answered: it goes after that Run."""
        ...

    async def complete_work(self, work_id: int, now: datetime) -> None: ...

    async def retry_work(
        self, work_id: int, error: str, not_before: datetime, now: datetime
    ) -> None:
        """The attempt failed: put the item back to pending, not to be claimed before
        `not_before`."""
        ...

    async def next_retry_at(self) -> datetime | None:
        """When the earliest item waiting for a retry is due, if any."""
        ...

    async def fail_work(self, work_id: int, error: str, now: datetime) -> None:
        """Move the item to the dead letter: its Thread is now failed."""
        ...

    async def retry_failed(self, thread_id: str, now: datetime) -> WorkItem:
        """Enqueue the Thread's dead-lettered work again (at the back of the queue) and return
        the new pending item. Raises `ThreadNotFound`, and `ThreadNotFailed` unless the
        Thread's latest work is in the dead letter."""
        ...

    async def requeue_interrupted(self, now: datetime) -> list[WorkItem]:
        """Startup: work left `running` by a stopped Agent goes back to the front of the queue
        (the stopped attempt does not count as a failure). Returns those items."""
        ...
