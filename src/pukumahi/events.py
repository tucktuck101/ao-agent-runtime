"""Live events: what the Agent publishes while it works, and the in-process bus that fans
them out to every connected client (the `/events` stream)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

# Event types. A reply is answered by exactly one terminal event (`done` or `failed`);
# every reply event carries `in_reply_to`, the id of the person's message being answered.
REPLY_STARTED = "reply.started"
REPLY_DELTA = "reply.delta"  # data: in_reply_to, text
# data: in_reply_to, message_id (None when the Thread was deleted while the Agent was answering)
REPLY_DONE = "reply.done"
# The attempt failed and the work will be tried again once the wait is over (it is not
# terminal). data: in_reply_to, error, attempt (the one that failed), retry_in (seconds)
REPLY_RETRYING = "reply.retrying"
# Terminal: the work failed for good and is in the dead letter (its Thread is failed).
# data: in_reply_to, error
REPLY_FAILED = "reply.failed"
MESSAGE_RECEIVED = "message.received"  # a person's message was stored. data: message_id
# The Agent produced something for the person (an entry of Messages out). Delivered live to
# every open CLI, and replayed to a CLI that connects asking for it until some CLI
# acknowledges it. data: id (production order), kind, plus the kind's payload
# (`message`: message_id; `failed`: message_id, error, attempts: the work was dead-lettered;
# `resumed`: message_id: the work was interrupted by a restart and is being picked up again).
MESSAGE_OUT = "message.out"
# Tool activity inside a reply, between `reply.started` and the terminal event; carries
# `in_reply_to` and the model's `call_id`.
TOOL_STARTED = "tool.started"  # data: call_id, name, arguments
TOOL_FINISHED = "tool.finished"  # data: call_id, name, text, is_error
# A Thread left the Inbox (archived) or no longer exists (deleted). Lets other CLIs refresh.
THREAD_ARCHIVED = "thread.archived"
THREAD_DELETED = "thread.deleted"
# Approvals (#7): a Run is parked on a question for the person, and the question was answered
# (or dropped). `data.approval` is the Approval as `wire.approval_to_dict` shows it;
# `in_reply_to` is its `message_id`, so a `send` waiting for that reply sees them. An Approval
# is also a Message out of kind `approval` (for the Inbox and its Notification).
APPROVAL_REQUESTED = "approval.requested"
APPROVAL_RESOLVED = "approval.resolved"
# A Task fired: a Run started a new Thread (`thread_id`) and queued it. The Inbox has a new
# Thread; the Run's result arrives later as a `message.out`. data: task_id, run_id
TASK_FIRED = "task.fired"
HELLO = "hello"  # first event on every stream: the subscription is live


@dataclass(frozen=True)
class Event:
    type: str
    thread_id: str | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "thread_id": self.thread_id, "data": self.data}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Event:
        return cls(type=raw["type"], thread_id=raw["thread_id"], data=raw["data"])


class EventBus:
    def __init__(self) -> None:
        self._queues: set[asyncio.Queue[Event | None]] = set()
        self._closed = False

    def publish(self, event: Event) -> None:
        for queue in self._queues:
            queue.put_nowait(event)

    @contextmanager
    def subscribe(self) -> Iterator[AsyncIterator[Event]]:
        """Receive every event published from now on, until the bus closes."""
        queue: asyncio.Queue[Event | None] = asyncio.Queue()
        if self._closed:
            queue.put_nowait(None)
        self._queues.add(queue)
        try:
            yield _drain(queue)
        finally:
            self._queues.discard(queue)

    def close(self) -> None:
        """End every subscription (the Agent is stopping)."""
        self._closed = True
        for queue in self._queues:
            queue.put_nowait(None)


async def _drain(queue: asyncio.Queue[Event | None]) -> AsyncIterator[Event]:
    while (event := await queue.get()) is not None:
        yield event
