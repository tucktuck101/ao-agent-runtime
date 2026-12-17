"""The client API: localhost HTTP, JSON, plus a server-sent-events stream.

    POST /messages        {"thread_id": str | null, "text": str} -> SentMessage
    GET  /threads/{id}    -> ThreadView
    GET  /events          text/event-stream of `Event`s (first one is `hello`)

Errors are `{"error": str}` with a 4xx status. Handlers only translate HTTP to `Agent`
operations; behaviour lives in `Agent`.
"""

from __future__ import annotations

import contextlib
import json
from typing import Any

from aiohttp import web

from pukumahi.agent import Agent
from pukumahi.data.storage import ThreadNotFound
from pukumahi.events import HELLO, Event
from pukumahi.wire import SentMessage

AGENT = web.AppKey("agent", Agent)


def build_app(agent: Agent) -> web.Application:
    app = web.Application()
    app[AGENT] = agent
    app.router.add_post("/messages", post_message)
    app.router.add_get("/threads/{thread_id}", get_thread)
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
    return web.json_response(SentMessage(stored.thread_id, stored.id).to_dict())


async def get_thread(request: web.Request) -> web.Response:
    try:
        view = await request.app[AGENT].get_thread(request.match_info["thread_id"])
    except ThreadNotFound as exc:
        return _error(404, str(exc))
    return web.json_response(view.to_dict())


async def get_events(request: web.Request) -> web.StreamResponse:
    response = web.StreamResponse(
        headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"}
    )
    await response.prepare(request)
    with request.app[AGENT].events.subscribe() as events, contextlib.suppress(ConnectionResetError):
        await _send(response, Event(HELLO))
        async for event in events:
            await _send(response, event)  # raises when the client has gone away
    return response


async def _send(response: web.StreamResponse, event: Event) -> None:
    payload: dict[str, Any] = event.to_dict()
    await response.write(f"data: {json.dumps(payload)}\n\n".encode())
