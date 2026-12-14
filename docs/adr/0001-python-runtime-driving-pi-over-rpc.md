# Python runtime driving Pi over RPC

The always-on runtime is written in Python, but Pi's SDK is TypeScript-only. The runtime therefore runs the pinned Pi CLI as a long-lived child process (`pi --mode rpc`) and controls it through Pi's documented JSONL RPC protocol. It does not embed the SDK. RPC is Pi's own supported integration path for other languages and isolated processes, so the vision's "Pi native first" principle still holds.

## Considered Options

- **TypeScript runtime on the in-process SDK.** This gives the richest API: inline extensions, direct event hooks and the faux provider for tests. It was rejected because the runtime is meant to be Python.
- **Pi print/JSON mode per task.** Simpler, but every invocation is a new process. That rules out steering, queued follow-ups and extension UI round-trips, which are needed for interruptible execution and human-in-the-loop.

## Consequences

- **Two runtimes in every deployment.** Each deployment needs both Python and Node.js (≥22.19). Pi is pinned in `pi/package.json` / `pi/package-lock.json`, which is why a Node manifest sits inside a Python repo.
- **TypeScript-only hooks.** Pi extensions remain TypeScript. Anything RPC cannot do needs a TypeScript extension, for example prompt injection via `before_agent_start` or blocking tool calls via `tool_call`. Tools written in Python have to reach Pi through MCP.
- **Free isolation.** The process boundary is a security asset. The Pi child can run with a reduced environment, its own credentials and its own working directory.
- **Upgrade risk sits at one interface.** The RPC protocol is the coupling point, so an upstream upgrade is a version bump plus protocol-level tests.
