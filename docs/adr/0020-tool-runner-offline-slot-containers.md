# Tool runner: offline slot containers with brokered egress

Tool calls used to run as subprocesses of the Harness, which holds provider credentials and state, so a prompt-injected agent could reach both. Every untrusted process or file operation now runs in a **tool runner**: a Docker container per **slot**, always, with no credentials, no Harness code and no general network. Its only route is the link to the broker (ADR-0017). A Run is bound to one slot while it executes tools. Each slot has per-Run scratch, and the deploy-time persistent workspace areas are mounted behind permission gates so a tool process enters only the areas its Run is attached to. Stdio MCP servers run in their own sandboxed host containers. Built-in shell and file tools, hooks and policy checks stay as before, with the tool runner as the wall.

Details: `docs/design/execution.md`.

## Considered Options

- **Subprocesses of the Harness inside one container, scrubbed environment** (the earlier ADR-0005). Dropped: the Harness's credentials and state share the container with any compromised tool process.
- **Container boundary only.** Rejected: a prompt-injected agent could read credentials and state inside the container.
- **A microVM or gVisor sandbox per tool call.** Rejected for now as heavy and infrastructure-bound; the slot interface leaves room for another runner.
- **A runner that is optional in dev.** Rejected: two behaviours to keep in sync.
