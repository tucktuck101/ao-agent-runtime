# Tool runner: offline slot containers with brokered egress

Tool calls used to run as subprocesses of the Harness, which holds provider credentials and state, so a prompt-injected agent could reach both. Every untrusted process or file operation now runs in a **tool runner**: a Docker container per **slot**, always, with no credentials, no Harness code and no general network. Its only route is the link to the broker (ADR-0017). A Run is bound to one slot while it executes tools. Each slot has per-Run scratch (deleted when the Run ends, not backed up) and its own private copy of every persistent area declared in `agent.yaml`, persistent across that slot's Runs, so nothing is shared between slots and read-write caches need no serialisation. An area carries no trust state: whatever a tool reads from it is `external` content, whoever wrote it. An erasure resets the area copies of every agent of the platform (areas cannot be scanned), each when its slot is not bound, and the hold's cancellation of the held agents' Runs deletes their scratch, so area files are never searched for erased content. Areas mirror upstream sources: a refill from an upstream that still contains the subject is new ingestion, outside the erasure boundary. An area over its quota is reset. Controls bypass slots, and a resumed Run takes the next free ordinary slot ahead of new work. MCP hosting is Later (ADR-0017). Built-in shell and file tools, hooks and policy checks stay as before, with the tool runner as the wall.

Details: `docs/design/execution.md`.

## Considered Options

- **Subprocesses of the Harness inside one container, scrubbed environment** (the earlier ADR-0005). Dropped: the Harness's credentials and state share the container with any compromised tool process.
- **Container boundary only.** Rejected: a prompt-injected agent could read credentials and state inside the container.
- **A microVM or gVisor sandbox per tool call.** Rejected for now as heavy and infrastructure-bound; the slot interface leaves room for another runner.
- **A runner that is optional in dev.** Rejected: two behaviours to keep in sync.
- **Shared persistent areas behind permission gates** (gate groups, double mounts, attachment locks, area-blocked selection, pinning). Replaced by private areas per slot: one copy per slot costs disk and an extra clone, and removes every lock and the selection constraints they caused.
- **Borrowed slots** (a Run lending its slot to controls or resumptions). Removed: controls bypass slots and resumptions take priority at the next free ordinary slot, so the borrowing state machine is unnecessary.
- **Trust labels on areas** (a label, a trusted-writer rule and an `ao area relabel` command). Dropped: every area is `external`, which removes a path to raise trust.
- **Subject-index and scan erasure of area files, with per-slot review.** Replaced by resetting the area copies of every agent: areas are rebuilt from their sources, so nothing in them needs searching.
- **Scratch retention by tar export, then by a rename inside the slot volume with 24-hour retention.** Both dropped: scratch is deleted when the Run ends, which removes the retained-scratch inventory, its eviction and its place in erasure. Later: opt-in debug retention.
- **Blocking a Run when an area is over quota.** Replaced by resetting the area copy: areas are rebuilt from their sources, so there is no blocked state to operate.
