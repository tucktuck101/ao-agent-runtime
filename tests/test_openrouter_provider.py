"""The OpenRouter adapter, run through the real `openai` SDK against a local stub server that
speaks the OpenAI streaming chat-completions protocol. No network."""

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from pukumahi.harness.messages import (
    AssistantMessage,
    TextBlock,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)
from pukumahi.harness.provider import Context, Done, ProviderEvent, TextDelta, ToolSpec
from pukumahi.harness.providers.openrouter import OpenRouterProvider


class StubOpenRouter:
    """Replies to every request with the next scripted list of `delta`s (or an HTTP error)."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.auth_headers: list[str] = []
        self.responses: list[list[tuple[dict[str, Any], str | None]] | int] = []

    async def handle(self, request: web.Request) -> web.StreamResponse:
        self.requests.append(await request.json())
        self.auth_headers.append(request.headers["Authorization"])
        scripted = self.responses.pop(0)
        if isinstance(scripted, int):
            return web.json_response({"error": {"message": "bad key"}}, status=scripted)
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        for delta, finish in scripted:
            chunk = {
                "id": "c1",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "m",
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }
            await response.write(f"data: {json.dumps(chunk)}\n\n".encode())
        await response.write(b"data: [DONE]\n\n")
        return response


@pytest.fixture
async def stub() -> AsyncIterator[tuple[StubOpenRouter, OpenRouterProvider]]:
    stub = StubOpenRouter()
    app = web.Application()
    app.router.add_post("/api/v1/chat/completions", stub.handle)
    async with TestServer(app) as server:
        yield stub, OpenRouterProvider("sk-test", base_url=str(server.make_url("/api/v1")))


async def collect(
    provider: OpenRouterProvider, context: Context
) -> tuple[list[str], AssistantMessage]:
    events: list[ProviderEvent] = [e async for e in provider.stream("some/model", context)]
    *deltas, done = events
    assert all(isinstance(e, TextDelta) for e in deltas)
    assert isinstance(done, Done)
    return [e.text for e in deltas if isinstance(e, TextDelta)], done.message


async def test_streams_text_and_sends_history_with_system_prompt(
    stub: tuple[StubOpenRouter, OpenRouterProvider],
) -> None:
    server, provider = stub
    server.responses.append(
        [({"content": "Hel"}, None), ({"content": "lo"}, None), ({}, "stop")],
    )

    deltas, message = await collect(
        provider, Context("be brief", (UserMessage("hi"), AssistantMessage((TextBlock("yo"),))))
    )

    assert deltas == ["Hel", "lo"]
    assert message == AssistantMessage((TextBlock("Hello"),), stop_reason="stop")
    assert server.auth_headers == ["Bearer sk-test"]
    assert server.requests[0]["model"] == "some/model"
    assert server.requests[0]["messages"] == [
        {"role": "system", "content": "be brief"},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "yo"},
    ]


async def test_assembles_tool_calls_and_sends_tool_results_back(
    stub: tuple[StubOpenRouter, OpenRouterProvider],
) -> None:
    server, provider = stub
    server.responses.append(
        [
            (
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_9",
                            "type": "function",
                            "function": {"name": "read", "arguments": '{"pa'},
                        }
                    ]
                },
                None,
            ),
            ({"tool_calls": [{"index": 0, "function": {"arguments": 'th": "a.txt"}'}}]}, None),
            ({}, "tool_calls"),
        ]
    )
    read = ToolSpec("read", "Read a file", {"type": "object", "properties": {}})

    _, message = await collect(provider, Context("sys", (UserMessage("open a.txt"),), (read,)))

    call = ToolCall(id="call_9", name="read", arguments={"path": "a.txt"})
    assert message == AssistantMessage((call,), stop_reason="tool_use")
    assert server.requests[0]["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "read",
                "description": "Read a file",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]

    server.responses.append([({"content": "done"}, None), ({}, "stop")])
    history = (UserMessage("open a.txt"), message, ToolResultMessage("call_9", "read", "contents"))
    await collect(provider, Context("sys", history))
    assert server.requests[1]["messages"][2:] == [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_9",
                    "type": "function",
                    "function": {"name": "read", "arguments": '{"path": "a.txt"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_9", "content": "contents"},
    ]


async def test_api_errors_end_the_stream_with_an_error_message_instead_of_raising(
    stub: tuple[StubOpenRouter, OpenRouterProvider],
) -> None:
    server, provider = stub
    server.responses.append(401)

    deltas, message = await collect(provider, Context("sys", (UserMessage("hi"),)))

    assert deltas == []
    assert message.stop_reason == "error"
    assert message.error is not None and "bad key" in message.error
