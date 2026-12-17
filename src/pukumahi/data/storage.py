"""The storage interface: the only way the rest of the Agent reaches persistent state.

Narrow on purpose (spec: "SQLite can be replaced later"). It grows one operation at a time as
tickets need them: Tasks, Runs, Approvals and Messages out arrive with their tickets. Nothing
outside the implementation (`data/sqlite.py`) may import `sqlite3`; ruff enforces it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from pukumahi.harness.messages import Message


class ThreadNotFound(Exception):
    def __init__(self, thread_id: str) -> None:
        super().__init__(f"no such thread: {thread_id}")
        self.thread_id = thread_id


@dataclass(frozen=True)
class Thread:
    id: str
    created_at: datetime
    updated_at: datetime  # latest activity; the Inbox sorts on it


@dataclass(frozen=True)
class StoredMessage:
    id: int  # increasing in the order messages were stored
    thread_id: str
    message: Message
    created_at: datetime


WorkKind = Literal["chat"]


@dataclass(frozen=True)
class WorkItem:
    """One entry of Work in. `chat`: answer the Thread (the person's message is already stored)."""

    id: int
    kind: WorkKind
    thread_id: str
    message_id: int  # the person's message to answer
    attempts: int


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

    # Work in
    async def submit_chat(self, thread_id: str | None, text: str, now: datetime) -> StoredMessage:
        """Atomically store the person's message (creating the Thread if `thread_id` is None)
        and enqueue a `chat` work item. Raises `ThreadNotFound`."""
        ...

    async def claim_next_work(self, now: datetime) -> WorkItem | None:
        """Take the oldest pending item and mark it running, or return None."""
        ...

    async def complete_work(self, work_id: int, now: datetime) -> None: ...

    async def fail_work(self, work_id: int, error: str, now: datetime) -> None: ...
