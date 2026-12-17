"""The client API: localhost HTTP, JSON, plus a server-sent-events stream.

    POST /messages        {"thread_id": str | null, "text": str} -> SentMessage
    GET  /threads/{id}    -> ThreadView
    GET  /threads         -> {"threads": [ThreadSummary]}   (the Inbox)
    POST /threads/{id}/read                                  mark the Thread read
    GET  /events[?replay=1]  text/event-stream of `Event`s (first one is `hello`); with
                          `replay`, undelivered Messages out follow `hello` in order
    POST /messages-out/ack {"ids": [int]}                    mark Messages out delivered
    GET  /approvals[?thread_id=ID]  -> {"approvals": [Approval]}   the pending ones
    POST /approvals/{id}/answer {"answer": "once"|"always"|"deny"} -> Approval

Errors are `{"error": str}` with a 4xx status. Handlers only translate HTTP to `Agent`
operations; behaviour lives in `Agent`.
"""

from __future__ import annotations

import contextlib
import json
from typing import Any

from aiohttp import web

from pukumahi.agent import Agent, AlwaysAllowUnavailable, ApprovalPending
from pukumahi.data.storage import ApprovalNotFound, ApprovalNotPending, ThreadNotFound
from pukumahi.events import HELLO, MESSAGE_OUT, Event
from pukumahi.permissions import PermissionsError
from pukumahi.wire import SentMessage, approval_to_dict, out_message_event, summary_to_dict

AGENT = web.AppKey("agent", Agent)


def build_app(agent: Agent) -> web.Application:
    app = web.Application()
    app[AGENT] = agent
    app.router.add_post("/messages", post_message)
    app.router.add_get("/threads", list_threads)
    app.router.add_get("/threads/{thread_id}", get_thread)
    app.router.add_post("/threads/{thread_id}/read", mark_read)
    app.router.add_post("/messages-out/ack", ack_messages_out)
    app.router.add_get("/approvals", list_approvals)
    app.router.add_post("/approvals/{approval_id}/answer", answer_approval)
    app.router.add_get("/events", get_events)
    return app


def _error(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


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
        await request.app[AGENT].mark_read(request.match_info["thread_id"])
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
    await request.app[AGENT].acknowledge(ids)
    return web.json_response({})


async def list_approvals(request: web.Request) -> web.Response:
    approvals = await request.app[AGENT].list_approvals(request.query.get("thread_id"))
    return web.json_response({"approvals": [approval_to_dict(a) for a in approvals]})


async def answer_approval(request: web.Request) -> web.Response:
    try:
        approval_id = int(request.match_info["approval_id"])
        answer = (await request.json())["answer"]
        if answer not in ("once", "always", "deny"):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return _error(400, 'body must be {"answer": "once" | "always" | "deny"}')
    try:
        approval = await request.app[AGENT].answer_approval(approval_id, answer)
    except ApprovalNotFound as exc:
        return _error(404, str(exc))
    except (ApprovalNotPending, PermissionsError) as exc:
        return _error(409, str(exc))
    except AlwaysAllowUnavailable as exc:
        return _error(400, str(exc))
    return web.json_response(approval_to_dict(approval))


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
            for out in await agent.undelivered_out():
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
