"""Messages out: everything the Agent produces for the person goes through `Outbox.send`, which
stores it (the Thread becomes unread) and pushes it to every open CLI. A CLI that was not
connected gets it replayed until some CLI acknowledges it."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pukumahi.data.storage import OutKind, OutMessage, Storage
from pukumahi.harness.clock import Clock
from pukumahi.harness.events import EventBus
from pukumahi.harness.wire import out_message_event


class Outbox:
    def __init__(self, storage: Storage, events: EventBus, clock: Clock) -> None:
        self._storage = storage
        self._events = events
        self._clock = clock

    async def send(self, thread_id: str, kind: OutKind, payload: dict[str, Any]) -> OutMessage:
        """Queue a Message out for delivery and publish it live. Raises `ThreadNotFound`."""
        out = await self._storage.enqueue_out(thread_id, kind, payload, self._clock.now())
        self._events.publish(out_message_event(out))
        return out

    async def undelivered(self) -> list[OutMessage]:
        """Messages out no CLI has acknowledged yet, in production order."""
        return await self._storage.list_undelivered_out()

    async def acknowledge(self, ids: Sequence[int]) -> None:
        """A CLI confirms it received these Messages out; they are delivered for everyone."""
        await self._storage.ack_out(ids, self._clock.now())
