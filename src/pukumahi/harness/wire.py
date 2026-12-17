"""Types that cross the client API boundary, with their JSON forms.

Server (`api.py`) and client (`client.py`) both use these; nothing else defines JSON shapes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pukumahi.data.memory import MemoryView
from pukumahi.data.storage import (
    Approval,
    OutMessage,
    StoredMessage,
    Task,
    Thread,
    ThreadSummary,
)
from pukumahi.harness.events import MESSAGE_OUT, Event
from pukumahi.harness.messages import message_from_dict, message_to_dict


@dataclass(frozen=True)
class SentMessage:
    """Result of sending: where the message went and which message to wait for a reply to."""

    thread_id: str
    message_id: int

    def to_dict(self) -> dict[str, Any]:
        return {"thread_id": self.thread_id, "message_id": self.message_id}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> SentMessage:
        return cls(thread_id=raw["thread_id"], message_id=raw["message_id"])


@dataclass(frozen=True)
class ThreadView:
    thread: Thread
    messages: list[StoredMessage]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.thread.id,
            "created_at": self.thread.created_at.isoformat(),
            "updated_at": self.thread.updated_at.isoformat(),
            "failed": self.thread.failed,
            "messages": [_stored_to_dict(m) for m in self.messages],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ThreadView:
        thread = Thread(
            id=raw["id"],
            created_at=datetime.fromisoformat(raw["created_at"]),
            updated_at=datetime.fromisoformat(raw["updated_at"]),
            failed=raw["failed"],
        )
        messages = [_stored_from_dict(thread.id, m) for m in raw["messages"]]
        return cls(thread=thread, messages=messages)


def retry_queued_text(thread_id: str) -> str:
    """What `/retry` and the Agent's `retry_thread` Tool answer, so both read the same."""
    return f"Thread {thread_id} is queued to run again."


def summary_to_dict(summary: ThreadSummary) -> dict[str, Any]:
    thread = summary.thread
    return {
        "id": thread.id,
        "created_at": thread.created_at.isoformat(),
        "updated_at": thread.updated_at.isoformat(),
        "failed": thread.failed,
        "unread": summary.unread,
        "last_message": _stored_to_dict(summary.last_message),
    }


def summary_from_dict(raw: dict[str, Any]) -> ThreadSummary:
    thread = Thread(
        id=raw["id"],
        created_at=datetime.fromisoformat(raw["created_at"]),
        updated_at=datetime.fromisoformat(raw["updated_at"]),
        failed=raw["failed"],
    )
    return ThreadSummary(thread, raw["unread"], _stored_from_dict(thread.id, raw["last_message"]))


def approval_to_dict(approval: Approval) -> dict[str, Any]:
    return {
        "id": approval.id,
        "thread_id": approval.thread_id,
        "kind": approval.kind,
        "state": approval.state,
        "answer": approval.answer,
        "message_id": approval.message_id,
        "call_id": approval.call_id,
        "subject": approval.subject,
        "created_at": approval.created_at.isoformat(),
        "answered_at": approval.answered_at.isoformat() if approval.answered_at else None,
    }


def approval_from_dict(raw: dict[str, Any]) -> Approval:
    return Approval(
        id=raw["id"],
        thread_id=raw["thread_id"],
        kind=raw["kind"],
        state=raw["state"],
        answer=raw["answer"],
        message_id=raw["message_id"],
        call_id=raw["call_id"],
        subject=raw["subject"],
        created_at=datetime.fromisoformat(raw["created_at"]),
        answered_at=datetime.fromisoformat(raw["answered_at"]) if raw["answered_at"] else None,
    )


def approval_event(type: str, approval: Approval) -> Event:
    """An approval event: `type` is `APPROVAL_REQUESTED` or `APPROVAL_RESOLVED`."""
    data = {"in_reply_to": approval.message_id, "approval": approval_to_dict(approval)}
    return Event(type, approval.thread_id, data)


def task_to_dict(task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "kind": task.kind,
        "prompt": task.prompt,
        "status": task.status,
        "trigger": task.trigger,
        "next_due_at": task.next_due_at.isoformat() if task.next_due_at else None,
        "created_at": task.created_at.isoformat(),
        "last_run_at": task.last_run_at.isoformat() if task.last_run_at else None,
        "run_count": task.run_count,
        "ask_before_run": task.ask_before_run,
        "skip_if_pending": task.skip_if_pending,
    }


def task_from_dict(raw: dict[str, Any]) -> Task:
    def moment(key: str) -> datetime | None:
        return datetime.fromisoformat(raw[key]) if raw[key] else None

    created_at = moment("created_at")
    assert created_at is not None
    return Task(
        id=raw["id"],
        kind=raw["kind"],
        prompt=raw["prompt"],
        status=raw["status"],
        trigger=raw["trigger"],
        next_due_at=moment("next_due_at"),
        created_at=created_at,
        last_run_at=moment("last_run_at"),
        run_count=raw["run_count"],
        ask_before_run=raw["ask_before_run"],
        skip_if_pending=raw["skip_if_pending"],
    )


def out_message_event(out: OutMessage) -> Event:
    """How a Message out travels on the event stream."""
    return Event(MESSAGE_OUT, out.thread_id, {"id": out.id, "kind": out.kind, **out.payload})


def _stored_to_dict(m: StoredMessage) -> dict[str, Any]:
    return {
        "id": m.id,
        "message": message_to_dict(m.message),
        "created_at": m.created_at.isoformat(),
    }


def _stored_from_dict(thread_id: str, raw: dict[str, Any]) -> StoredMessage:
    return StoredMessage(
        id=raw["id"],
        thread_id=thread_id,
        message=message_from_dict(raw["message"]),
        created_at=datetime.fromisoformat(raw["created_at"]),
    )


def memory_to_dict(view: MemoryView) -> dict[str, Any]:
    return {"index": view.index, "topics": view.topics}


def memory_from_dict(raw: dict[str, Any]) -> MemoryView:
    return MemoryView(index=raw["index"], topics=raw["topics"])
