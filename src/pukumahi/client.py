"""Python client for the Agent's client API. Used by the CLI and by tests."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Any, Self
from urllib.parse import quote

import aiohttp

from pukumahi.data.memory import MemoryView
from pukumahi.data.storage import (
    PLAIN_RUNS,
    Approval,
    ApprovalAnswer,
    RunOptions,
    Task,
    ThreadSummary,
)
from pukumahi.harness.events import (
    HELLO,
    REPLY_DELTA,
    REPLY_DONE,
    REPLY_FAILED,
    TOOL_STARTED,
    Event,
)
from pukumahi.harness.wire import (
    SentMessage,
    ThreadView,
    approval_from_dict,
    memory_from_dict,
    summary_from_dict,
    task_from_dict,
)


class AgentError(Exception):
    """The Agent could not be reached or rejected the request."""


class NotFound(AgentError):
    """The Thread asked for does not exist (any more)."""


@dataclass(frozen=True)
class ReplyResult:
    thread_id: str
    text: str
    error: str | None  # set when the reply failed


class ReplyStream:
    """The events answering one sent message: iterate to stream them; ends after the terminal
    `reply.done` / `reply.failed`."""

    def __init__(self, sent: SentMessage, events: AsyncIterator[Event]) -> None:
        self.sent = sent
        self._events = events

    async def __aiter__(self) -> AsyncIterator[Event]:
        async for event in self._events:
            if event.data.get("in_reply_to") != self.sent.message_id:
                continue
            yield event
            if event.type in (REPLY_DONE, REPLY_FAILED):
                return
        raise AgentError("the Agent stopped before finishing the reply")

    async def result(self) -> ReplyResult:
        text: list[str] = []
        async for event in self:
            if event.type == REPLY_DELTA:
                text.append(event.data["text"])
            elif event.type == TOOL_STARTED and text and not text[-1].endswith("\n"):
                text.append("\n")  # the model's next words start a new line
            elif event.type == REPLY_FAILED:
                return ReplyResult(self.sent.thread_id, "".join(text), event.data["error"])
        return ReplyResult(self.sent.thread_id, "".join(text), None)


class AgentClient:
    def __init__(self, url: str) -> None:
        self._url = url.rstrip("/")
        # No total timeout: event streams and replies are long-lived.
        self._session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=None, sock_connect=5)
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        await self._session.close()

    async def send_message(self, text: str, thread_id: str | None = None) -> SentMessage:
        body = await self._request("POST", "/messages", {"text": text, "thread_id": thread_id})
        return SentMessage.from_dict(body)

    async def get_thread(self, thread_id: str) -> ThreadView:
        return ThreadView.from_dict(await self._request("GET", f"/threads/{thread_id}"))

    async def list_threads(self) -> list[ThreadSummary]:
        """The Inbox: Threads by latest activity, with unread marks."""
        body = await self._request("GET", "/threads")
        return [summary_from_dict(raw) for raw in body["threads"]]

    async def retry_thread(self, thread_id: str) -> SentMessage:
        """Run a failed Thread's work again. `sent.message_id` is the message being answered."""
        return SentMessage.from_dict(await self._request("POST", f"/threads/{thread_id}/retry"))

    async def mark_read(self, thread_id: str) -> None:
        await self._request("POST", f"/threads/{thread_id}/read")

    async def archive_thread(self, thread_id: str) -> None:
        """Hide the Thread from the Inbox. Raises `AgentError` if there is no such Thread."""
        await self._request("POST", f"/threads/{thread_id}/archive")

    async def delete_thread(self, thread_id: str) -> None:
        """Delete the Thread. Raises `AgentError` if there is no such Thread."""
        await self._request("DELETE", f"/threads/{thread_id}")

    async def ack(self, ids: Sequence[int]) -> None:
        """Confirm Messages out (their `id`s) were received; they stop being replayed."""
        await self._request("POST", "/messages-out/ack", {"ids": list(ids)})

    async def list_approvals(self, thread_id: str | None = None) -> list[Approval]:
        """Pending Approvals, oldest first (of one Thread, or all)."""
        path = "/approvals" if thread_id is None else f"/approvals?thread_id={quote(thread_id)}"
        body = await self._request("GET", path)
        return [approval_from_dict(raw) for raw in body["approvals"]]

    async def answer_approval(self, approval_id: int, answer: ApprovalAnswer) -> Approval:
        """Answer a pending Approval: approve `once`, `always` allow (adds the exact
        Permission), `always_pattern` (adds the subcommand pattern the Approval offers, its
        subject's `always_pattern_rule`), or `deny` (ends the Run). Raises `AgentError` if it was
        already answered."""
        body = await self._request("POST", f"/approvals/{approval_id}/answer", {"answer": answer})
        return approval_from_dict(body)

    async def list_tasks(self) -> list[Task]:
        """The active Tasks (Schedules, Timers and Watches)."""
        body = await self._request("GET", "/tasks")
        return [task_from_dict(raw) for raw in body["tasks"]]

    async def create_schedule(
        self, cron: str, prompt: str, options: RunOptions = PLAIN_RUNS
    ) -> Task:
        """Create a Schedule from a five-field cron expression (read in the Agent's local
        time zone). `options`: see `RunOptions` (asking first; keeping a pending Approval)."""
        body = {"kind": "schedule", "cron": cron, "prompt": prompt}
        return task_from_dict(await self._request("POST", "/tasks", body | _options_body(options)))

    async def create_timer(
        self,
        prompt: str,
        *,
        in_seconds: float | None = None,
        at: str | None = None,
        options: RunOptions = PLAIN_RUNS,
    ) -> Task:
        """Create a Timer due in `in_seconds`, or at `at` (ISO date and time, local)."""
        body = {"kind": "timer", "prompt": prompt, "in_seconds": in_seconds, "at": at}
        return task_from_dict(await self._request("POST", "/tasks", body | _options_body(options)))

    async def create_watch(
        self,
        prompt: str,
        interval_seconds: float,
        *,
        folder: str | None = None,
        url: str | None = None,
        options: RunOptions = PLAIN_RUNS,
    ) -> Task:
        """Create a Watch on a workspace `folder` or a `url`, polled every `interval_seconds`;
        a Run starts only when its content changes."""
        body = {
            "kind": "watch",
            "prompt": prompt,
            "interval_seconds": interval_seconds,
            "folder": folder,
            "url": url,
        }
        return task_from_dict(await self._request("POST", "/tasks", body | _options_body(options)))

    async def cancel_task(self, task_id: int) -> Task:
        return task_from_dict(await self._request("POST", f"/tasks/{task_id}/cancel"))

    async def advance_clock(self, seconds: float) -> datetime:
        """Move the Agent's clock `seconds` ahead and return the time it now shows. Only an
        Agent started for tests (`PUKUMAHI_FAST_FORWARD=1`, fake provider) allows it; any other
        raises `NotFound`."""
        body = await self._request("POST", "/clock/advance", {"seconds": seconds})
        return datetime.fromisoformat(body["now"])

    async def get_memory(self) -> MemoryView:
        return memory_from_dict(await self._request("GET", "/memory"))

    async def remember(self, fact: str, topic: str | None = None) -> str:
        """Save a fact; returns what the Agent did. Raises `AgentError` if it is rejected."""
        body = await self._request("POST", "/memory/remember", {"fact": fact, "topic": topic})
        return str(body["text"])

    async def forget(self, fact: str) -> str:
        """Remove a fact; returns what was removed. Raises `AgentError` if no single stored
        fact matches."""
        body = await self._request("POST", "/memory/forget", {"fact": fact})
        return str(body["text"])

    @asynccontextmanager
    async def events(self, *, replay: bool = False) -> AsyncIterator[AsyncIterator[Event]]:
        """Subscribe to the live event stream. The subscription is active on entry.

        With `replay`, Messages out no CLI has acknowledged yet are sent first (right after
        the subscription is live), in production order, then live events follow. Acknowledge
        them with `ack` once handled."""
        try:
            async with self._session.get(
                f"{self._url}/events", params={"replay": "1"} if replay else None
            ) as response:
                if response.status != 200:
                    raise AgentError(f"events stream failed: HTTP {response.status}")
                stream = _parse_events(response)
                hello = await anext(stream, None)
                if hello is None or hello.type != HELLO:
                    raise AgentError("events stream did not start")
                yield stream
        except aiohttp.ClientError as exc:
            raise self._unreachable(exc) from exc

    @asynccontextmanager
    async def send_and_stream(
        self, text: str, thread_id: str | None = None
    ) -> AsyncIterator[ReplyStream]:
        """Send a message and stream the reply. Subscribes first, so no event is missed."""
        async with self.events() as events:
            sent = await self.send_message(text, thread_id)
            yield ReplyStream(sent, events)

    @asynccontextmanager
    async def retry_and_stream(self, thread_id: str) -> AsyncIterator[ReplyStream]:
        """Retry a failed Thread and stream the new reply. Subscribes first."""
        async with self.events() as events:
            sent = await self.retry_thread(thread_id)
            yield ReplyStream(sent, events)

    async def retry(self, thread_id: str) -> ReplyResult:
        """Retry a failed Thread and wait for the complete reply."""
        async with self.retry_and_stream(thread_id) as reply:
            return await reply.result()

    async def send(self, text: str, thread_id: str | None = None) -> ReplyResult:
        """Send a message and wait for the complete reply."""
        async with self.send_and_stream(text, thread_id) as reply:
            return await reply.result()

    async def _request(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            async with self._session.request(method, f"{self._url}{path}", json=body) as response:
                payload: dict[str, Any] = await response.json()
                if response.status >= 400:
                    error = AgentError if response.status != 404 else NotFound
                    raise error(payload.get("error", f"HTTP {response.status}"))
                return payload
        except aiohttp.ClientError as exc:
            raise self._unreachable(exc) from exc

    def _unreachable(self, exc: aiohttp.ClientError) -> AgentError:
        return AgentError(f"cannot reach the Agent at {self._url}: {exc}")


def _options_body(options: RunOptions) -> dict[str, Any]:
    return {
        "ask_before_run": options.ask_before_run,
        "skip_if_pending": options.skip_if_pending,
    }


async def _parse_events(response: aiohttp.ClientResponse) -> AsyncIterator[Event]:
    data: list[str] = []
    async for raw in response.content:
        line = raw.decode().rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line.removeprefix("data:").lstrip())
        elif not line and data:
            yield Event.from_dict(json.loads("\n".join(data)))
            data = []
