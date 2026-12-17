"""Types that cross the client API boundary, with their JSON forms.

Server (`api.py`) and client (`client.py`) both use these; nothing else defines JSON shapes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pukumahi.data.memory import MemoryView
from pukumahi.data.storage import StoredMessage, Thread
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
            "messages": [
                {
                    "id": m.id,
                    "message": message_to_dict(m.message),
                    "created_at": m.created_at.isoformat(),
                }
                for m in self.messages
            ],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ThreadView:
        thread = Thread(
            id=raw["id"],
            created_at=datetime.fromisoformat(raw["created_at"]),
            updated_at=datetime.fromisoformat(raw["updated_at"]),
        )
        messages = [
            StoredMessage(
                id=m["id"],
                thread_id=thread.id,
                message=message_from_dict(m["message"]),
                created_at=datetime.fromisoformat(m["created_at"]),
            )
            for m in raw["messages"]
        ]
        return cls(thread=thread, messages=messages)


def memory_to_dict(view: MemoryView) -> dict[str, Any]:
    return {"index": view.index, "topics": view.topics}


def memory_from_dict(raw: dict[str, Any]) -> MemoryView:
    return MemoryView(index=raw["index"], topics=raw["topics"])
