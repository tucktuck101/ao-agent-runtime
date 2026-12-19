"""The client API: localhost HTTP, JSON, plus a server-sent-events stream.

    POST /messages        {"thread_id": str | null, "text": str} -> SentMessage
    GET  /threads/{id}    -> ThreadView
    GET  /memory          -> {"index": str, "topics": {name: str}}
    POST /memory/remember {"fact": str, "topic": str | null} -> {"text": str}
    POST /memory/forget   {"fact": str} -> {"text": str}
    GET  /threads         -> {"threads": [ThreadSummary]}   (the Inbox)
    POST /threads/{id}/read                                  mark the Thread read
    POST /threads/{id}/retry -> SentMessage   run a failed Thread's work again (409 if the
                          Thread has not failed)
    POST /threads/{id}/archive                               hide the Thread from the Inbox
    DELETE /threads/{id}                                     delete the Thread
    GET  /events[?replay=1]  text/event-stream of `Event`s (first one is `hello`); with
                          `replay`, undelivered Messages out follow `hello` in order
    POST /messages-out/ack {"ids": [int]}                    mark Messages out delivered
    GET  /approvals[?thread_id=ID]  -> {"approvals": [Approval]}   the pending ones
    POST /approvals/{id}/answer {"answer": "once"|"always"|"always_pattern"|"deny"} -> Approval
    GET  /tasks           -> {"tasks": [Task]}              the active Tasks
    POST /tasks           {"kind": "schedule", "prompt": str, "cron": str}
                          {"kind": "watch", "prompt": str, "interval_seconds": number,
                           "folder": str | "url": str}
                          {"kind": "timer", "prompt": str, "in_seconds": number | "at": str}
                          each also takes "ask_before_run": bool, "skip_if_pending": bool
                          -> Task
    POST /tasks/{id}/cancel                                  -> the cancelled Task
    POST /clock/advance   {"seconds": number > 0} -> {"now": ISO time}   move the Agent's
                          clock ahead. Only when the clock can be moved (an Agent started with
                          PUKUMAHI_FAST_FORWARD=1 and the fake provider, or a test's
                          ManualClock); any other Agent answers 404.

Errors are `{"error": str}` with a 4xx status. Handlers only translate HTTP to `Agent`
operations; behaviour lives in the Agent and its parts.

The API has no login, so it is closed to web pages (`_guard`): a request with an `Origin`
header (what a browser adds to a cross-site request) is refused, a body must be
`application/json` (a `text/plain` form post needs no CORS preflight), and the `Host` header
must name this machine, which stops DNS rebinding.

Commands the bash Tool runs share the container's network with the Agent, so when the Tool user
is in force (`refuse_uid`) a connection opened by that account is refused too, whatever it asks
for (ADR-0006). The kernel names a connection's owner (`peers.socket_owner`), so nothing has to
be configured on the client side.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Awaitable, Callable
from typing import Any

from aiohttp import web

from pukumahi.data.memory import MemoryRejected
from pukumahi.data.storage import (
    ApprovalNotFound,
    ApprovalNotPending,
    RunOptions,
    TaskNotActive,
    TaskNotFound,
    ThreadNotFailed,
    ThreadNotFound,
)
from pukumahi.harness.agent import Agent, ApprovalPending
from pukumahi.harness.approvals import AlwaysAllowUnavailable
from pukumahi.harness.clock import CanAdvance
from pukumahi.harness.events import HELLO, MESSAGE_OUT, Event
from pukumahi.harness.permissions import PermissionsError
from pukumahi.harness.triggers import TaskError
from pukumahi.harness.wire import (
    SentMessage,
    approval_to_dict,
    memory_to_dict,
    out_message_event,
    summary_to_dict,
    task_to_dict,
)
from pukumahi.peers import ToolUserGuard

AGENT = web.AppKey("agent", Agent)
TOOL_USER_GUARD = web.AppKey("tool_user_guard", ToolUserGuard)
_MAX_ADVANCE = 10 * 365 * 24 * 3600  # seconds; far below what a timedelta can hold
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "[::1]"})


class ApiServer:
    """Serves an Agent's client API on `host:port` (port 0: pick a free one, see `port`).
    Stop it before the Agent: closing the event bus ends the open event streams.
    `guard`: refuses the connections the Tool user opens."""

    def __init__(
        self,
        agent: Agent,
        host: str = "127.0.0.1",
        port: int = 0,
        *,
        guard: ToolUserGuard | None = None,
    ) -> None:
        self._agent = agent
        self._host = host
        self.port = port
        self._guard = guard
        self._runner: web.AppRunner | None = None

    @property
    def url(self) -> str:
        return f"http://{self._host}:{self.port}"

    async def start(self) -> None:
        self._runner = web.AppRunner(build_app(self._agent, self._guard))
        await self._runner.setup()
        await web.TCPSite(self._runner, self._host, self.port).start()
        self.port = self._runner.addresses[0][1]

    async def stop(self) -> None:
        self._agent.events.close()
        if self._runner is not None:
            await self._runner.cleanup()


def build_app(agent: Agent, guard: ToolUserGuard | None = None) -> web.Application:
    app = web.Application(middlewares=[_guard])
    app[AGENT] = agent
    if guard is not None:
        app[TOOL_USER_GUARD] = guard
    app.router.add_post("/messages", post_message)
    app.router.add_get("/threads", list_threads)
    app.router.add_get("/threads/{thread_id}", get_thread)
    app.router.add_post("/threads/{thread_id}/read", mark_read)
    app.router.add_post("/threads/{thread_id}/retry", retry_thread)
    app.router.add_post("/threads/{thread_id}/archive", archive_thread)
    app.router.add_delete("/threads/{thread_id}", delete_thread)
    app.router.add_post("/messages-out/ack", ack_messages_out)
    app.router.add_get("/approvals", list_approvals)
    app.router.add_post("/approvals/{approval_id}/answer", answer_approval)
    app.router.add_get("/tasks", list_tasks)
    app.router.add_post("/tasks", create_task)
    app.router.add_post("/tasks/{task_id}/cancel", cancel_task)
    app.router.add_get("/events", get_events)
    app.router.add_get("/memory", get_memory)
    app.router.add_post("/memory/remember", post_remember)
    app.router.add_post("/memory/forget", post_forget)
    app.router.add_post("/clock/advance", advance_clock)
    return app


def _error(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


def _is_the_tool_user(request: web.Request) -> bool:
    guard = request.app.get(TOOL_USER_GUARD)
    transport = request.transport
    peer = transport.get_extra_info("peername") if transport else None
    local = transport.get_extra_info("sockname") if transport else None
    if guard is None or not isinstance(peer, tuple) or not isinstance(local, tuple):
        return False  # not applied, or a Unix socket
    return guard.refuses(peer, local)


@web.middleware
async def _guard(
    request: web.Request, handler: Callable[[web.Request], Awaitable[web.StreamResponse]]
) -> web.StreamResponse:
    host = request.headers.get("Host", "").lower()
    name = host.partition("]")[0] + "]" if host.startswith("[") else host.partition(":")[0]
    if name not in LOCAL_HOSTS:
        return _error(403, "this API answers only to localhost")
    if "Origin" in request.headers:
        return _error(403, "this API does not take requests from web pages")
    if _is_the_tool_user(request):
        return _error(403, "this API does not take requests from the Tool user's commands")
    if request.body_exists and request.content_type != "application/json":
        return _error(415, "the body must be application/json")
    return await handler(request)


async def post_message(request: web.Request) -> web.Response:
    agent = request.app[AGENT]
    try:
        body = await request.json()
        text = body["text"]
        thread_id = body.get("thread_id")
        if not isinstance(text, str) or not text.strip():
            raise ValueError
        if thread_id is not None and not isinstance(thread_id, str):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return _error(400, 'body must be {"text": non-empty string, "thread_id": string | null}')
    try:
        stored = await agent.send_message(thread_id, text)
    except ThreadNotFound as exc:
        return _error(404, str(exc))
    except ApprovalPending as exc:
        return _error(409, str(exc))
    return web.json_response(SentMessage(stored.thread_id, stored.id).to_dict())


async def get_thread(request: web.Request) -> web.Response:
    try:
        view = await request.app[AGENT].get_thread(request.match_info["thread_id"])
    except ThreadNotFound as exc:
        return _error(404, str(exc))
    return web.json_response(view.to_dict())


async def list_threads(request: web.Request) -> web.Response:
    summaries = await request.app[AGENT].list_threads()
    return web.json_response({"threads": [summary_to_dict(s) for s in summaries]})


async def mark_read(request: web.Request) -> web.Response:
    try:
        await request.app[AGENT].storage.mark_thread_read(request.match_info["thread_id"])
    except ThreadNotFound as exc:
        return _error(404, str(exc))
    return web.json_response({})


async def retry_thread(request: web.Request) -> web.Response:
    try:
        sent = await request.app[AGENT].retry_thread(request.match_info["thread_id"])
    except ThreadNotFound as exc:
        return _error(404, str(exc))
    except ThreadNotFailed as exc:
        return _error(409, str(exc))
    return web.json_response(sent.to_dict())


async def archive_thread(request: web.Request) -> web.Response:
    try:
        await request.app[AGENT].archive_thread(request.match_info["thread_id"])
    except ThreadNotFound as exc:
        return _error(404, str(exc))
    return web.json_response({})


async def delete_thread(request: web.Request) -> web.Response:
    try:
        await request.app[AGENT].delete_thread(request.match_info["thread_id"])
    except ThreadNotFound as exc:
        return _error(404, str(exc))
    return web.json_response({})


async def ack_messages_out(request: web.Request) -> web.Response:
    try:
        ids = (await request.json())["ids"]
        if not isinstance(ids, list) or not all(type(i) is int for i in ids):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return _error(400, 'body must be {"ids": [integer]}')
    await request.app[AGENT].outbox.acknowledge(ids)
    return web.json_response({})


async def list_approvals(request: web.Request) -> web.Response:
    approvals = await request.app[AGENT].storage.list_approvals(request.query.get("thread_id"))
    return web.json_response({"approvals": [approval_to_dict(a) for a in approvals]})


async def answer_approval(request: web.Request) -> web.Response:
    try:
        approval_id = int(request.match_info["approval_id"])
        answer = (await request.json())["answer"]
        if answer not in ("once", "always", "always_pattern", "deny"):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return _error(400, 'body must be {"answer": "once" | "always" | "always_pattern" | "deny"}')
    try:
        approval = await request.app[AGENT].approvals.answer(approval_id, answer)
    except ApprovalNotFound as exc:
        return _error(404, str(exc))
    except (ApprovalNotPending, PermissionsError) as exc:
        return _error(409, str(exc))
    except AlwaysAllowUnavailable as exc:
        return _error(400, str(exc))
    return web.json_response(approval_to_dict(approval))


async def list_tasks(request: web.Request) -> web.Response:
    tasks = await request.app[AGENT].scheduler.list_tasks()
    return web.json_response({"tasks": [task_to_dict(t) for t in tasks]})


async def create_task(request: web.Request) -> web.Response:
    tasks = request.app[AGENT].scheduler
    try:
        body = await request.json()
        kind, prompt = body["kind"], body["prompt"]
        cron = body.get("cron", "")
        in_seconds, at = body.get("in_seconds"), body.get("at")
        interval, folder, url = body.get("interval_seconds"), body.get("folder"), body.get("url")
        ask, skip = body.get("ask_before_run", False), body.get("skip_if_pending", False)
        if not isinstance(ask, bool) or not isinstance(skip, bool):
            raise ValueError
        if kind not in ("schedule", "timer", "watch") or not isinstance(prompt, str):
            raise ValueError
        if kind == "schedule" and not isinstance(cron, str):
            raise ValueError
        if in_seconds is not None and (
            isinstance(in_seconds, bool) or not isinstance(in_seconds, int | float)
        ):
            raise ValueError
        if at is not None and not isinstance(at, str):
            raise ValueError
        if kind == "watch" and (
            isinstance(interval, bool)
            or not isinstance(interval, int | float)
            or any(v is not None and not isinstance(v, str) for v in (folder, url))
        ):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return _error(
            400,
            'body must be {"kind": "schedule", "prompt": str, "cron": str} or '
            '{"kind": "timer", "prompt": str, "in_seconds": number} (or "at": str) or '
            '{"kind": "watch", "prompt": str, "interval_seconds": number, "folder": str} '
            '(or "url": str); each may add "ask_before_run": bool, "skip_if_pending": bool',
        )
    options = RunOptions(ask, skip)
    try:
        if kind == "schedule":
            task = await tasks.create_schedule(cron, prompt, options)
        elif kind == "timer":
            task = await tasks.create_timer(prompt, in_seconds=in_seconds, at=at, options=options)
        else:
            task = await tasks.create_watch(
                prompt, interval, folder=folder, url=url, options=options
            )
    except TaskError as exc:
        return _error(400, str(exc))
    return web.json_response(task_to_dict(task))


async def cancel_task(request: web.Request) -> web.Response:
    try:
        task_id = int(request.match_info["task_id"])
    except ValueError:
        return _error(400, "task id must be an integer")
    try:
        task = await request.app[AGENT].scheduler.cancel_task(task_id)
    except TaskNotFound as exc:
        return _error(404, str(exc))
    except TaskNotActive as exc:
        return _error(409, str(exc))
    return web.json_response(task_to_dict(task))


async def get_memory(request: web.Request) -> web.Response:
    return web.json_response(memory_to_dict(await request.app[AGENT].memory.view()))


async def _memory_body(request: web.Request, *, topic: bool) -> tuple[str, str | None]:
    """The `fact` (and optional `topic`) of a Memory request; ValueError if malformed."""
    try:
        body = await request.json()
        fact = body["fact"]
        topic_name = body.get("topic") if topic else None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError from None
    if not isinstance(fact, str) or not (topic_name is None or isinstance(topic_name, str)):
        raise ValueError
    return fact, topic_name


async def post_remember(request: web.Request) -> web.Response:
    try:
        fact, topic = await _memory_body(request, topic=True)
    except ValueError:
        return _error(400, 'body must be {"fact": string, "topic": string | null}')
    try:
        text = await request.app[AGENT].memory.remember(fact, topic)
    except MemoryRejected as exc:
        return _error(400, str(exc))
    return web.json_response({"text": text})


async def post_forget(request: web.Request) -> web.Response:
    try:
        fact, _ = await _memory_body(request, topic=False)
    except ValueError:
        return _error(400, 'body must be {"fact": string}')
    try:
        text = await request.app[AGENT].memory.forget(fact)
    except MemoryRejected as exc:
        return _error(400, str(exc))
    return web.json_response({"text": text})


async def advance_clock(request: web.Request) -> web.Response:
    agent = request.app[AGENT]
    clock = agent.clock
    if not isinstance(clock, CanAdvance):
        return _error(404, "this Agent's clock cannot be moved")
    try:
        seconds = (await request.json())["seconds"]
        if type(seconds) not in (int, float) or not 0 < seconds < _MAX_ADVANCE:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return _error(400, 'body must be {"seconds": a number greater than 0}')
    await clock.advance(seconds)
    return web.json_response({"now": agent.clock.now().isoformat()})


async def get_events(request: web.Request) -> web.StreamResponse:
    agent = request.app[AGENT]
    response = web.StreamResponse(
        headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"}
    )
    await response.prepare(request)
    with agent.events.subscribe() as events, contextlib.suppress(ConnectionResetError):
        await _send(response, Event(HELLO))
        # Subscribed before reading the backlog, so nothing produced meanwhile is missed; a
        # Message out can then arrive both ways, and `replayed_through` drops the second copy.
        replayed_through = 0
        if request.query.get("replay") == "1":
            for out in await agent.outbox.undelivered():
                await _send(response, out_message_event(out))
                replayed_through = out.id
        async for event in events:
            if event.type == MESSAGE_OUT and event.data["id"] <= replayed_through:
                continue
            await _send(response, event)  # raises when the client has gone away
    return response


async def _send(response: web.StreamResponse, event: Event) -> None:
    payload: dict[str, Any] = event.to_dict()
    await response.write(f"data: {json.dumps(payload)}\n\n".encode())
