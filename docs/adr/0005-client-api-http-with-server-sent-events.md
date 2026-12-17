# Client API: HTTP with server-sent events (aiohttp)

The Agent exposes its client API as localhost HTTP with JSON bodies, plus one server-sent-events stream (`GET /events`) for everything live: streamed replies, Notifications, delivery acknowledgements and Approvals. The Agent and its Python client both use `aiohttp`. Streams are one-way and the client sends through ordinary requests, so SSE keeps the protocol plain HTTP, debuggable with `curl`, and several CLIs can subscribe to the same stream.

## Considered Options

- **WebSocket.** Rejected because nothing needs client-to-server streaming, and it adds framing and reconnect logic over what SSE already gives.
- **gRPC.** Rejected as heavy for a localhost client of one Agent, and not inspectable with `curl`.
- **FastAPI/Starlette with uvicorn on the server and httpx on the client.** Rejected because `aiohttp` provides server and client in one dependency, and starting the server on an ephemeral port in-process (which the test harness relies on) needs no extra runner.
