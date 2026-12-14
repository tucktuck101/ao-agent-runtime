# Architecture

How the [vision](vision.md) maps onto this repository. The runtime is not implemented yet; this document fixes the shape and records what is still open.

## Layers and where they live

| Layer | Owner | Location |
|---|---|---|
| Application | Developer, per project | `agent/` |
| Always-on runtime | This template | `src/ao_runtime/` (Python) |
| Agent harness | Upstream Pi | `pi/` (pinned `@earendil-works/pi-coding-agent`) |

The runtime is Python; Pi is TypeScript. They meet at a process boundary: the runtime launches `pi --mode rpc` as a child process and exchanges JSONL over stdin/stdout ([ADR-0001](adr/0001-python-runtime-driving-pi-over-rpc.md)).

## Process model

```mermaid
flowchart LR
    subgraph Outside
        Humans
        Systems[External systems]
        Clock[Schedules]
    end

    subgraph Container[One agent deployment]
        subgraph Py[Python process: ao_runtime]
            Channels
            Events[Event bus]
            Scheduler
            Lifecycle
            StateStore[State]
            Harness[Harness client]
        end
        subgraph Node[Node process: pi --mode rpc]
            Session[Agent session]
            PiTools[Built-in tools]
            PiExt[Extensions / skills]
        end
        Volume[(State volume)]
    end

    Providers[LLM providers]
    MCP[MCP servers]

    Humans <--> Channels
    Systems <--> Channels
    Clock --> Scheduler
    Channels --> Events
    Scheduler --> Events
    Events --> Harness
    Lifecycle --> Harness
    Harness <-->|JSONL commands, responses, events| Session
    StateStore --> Volume
    Session --> Volume
    Session --> Providers
    Session --> PiTools
    Session --> PiExt
    Session --> MCP
```

Deterministic work (lifecycle, scheduling, routing, state, policy) runs in Python. LLM-driven work runs in Pi. This is the vision's *deterministic operations* principle made physical.

## Capability ownership

| Capability | Owner | Pi mechanism used | Runtime responsibility | Module |
|---|---|---|---|---|
| Agent lifecycle | Runtime | RPC process start, stdin EOF / SIGTERM shutdown | Start, supervise and restart the Pi child; suspend/resume intake; graceful drain | `lifecycle`, `harness` |
| Agentic execution | Pi | Agent session, tools, compaction, retries | Send work, consume events through `agent_settled` | `harness` |
| Declarative configuration | Runtime | CLI flags: model, tools, skills, extensions | Load and validate `agent.yaml`; translate it into Pi launch options | `config` |
| Persistent objectives | Runtime | Prompt content and/or a bridge extension (open) | Store objectives; present them to the agent; track progress | `objectives` |
| Event-driven operation | Runtime | `prompt` / `follow_up` commands | Ingest events, map them to work for the agent | `events` |
| Scheduled execution | Runtime | `prompt` / `follow_up` commands | Fire time- and interval-based triggers | `scheduling` |
| Interactive communication | Runtime | `prompt`, streamed `message_*` events | Channel interface for humans, agents and systems | `channels` |
| Interruptible execution | Pi + runtime | `steer`, `follow_up`, `abort`, `clear_queue` | Priorities and cancellation policy | `events`, `harness` |
| State management | Runtime | Session files (`--session-dir`) | Operational state across cycles and restarts | `state` |
| Configurable memory | Pi + runtime | Sessions, compaction, `new_session` / `switch_session` | Choose a strategy, e.g. one long-lived session or a session per task | `memory` |
| Extensibility | Pi + runtime | Extensions, skills, prompt templates, MCP | Python plugin contract; load the project's Pi resources | `extensions` |
| Human-in-the-loop | Pi + runtime | Extension UI sub-protocol (`extension_ui_request` / `_response`) | Route requests to a human channel, return answers, apply timeouts | `hitl` |
| Observability | Runtime | Session event stream, `get_session_stats` | Structured logs, health, metrics | `observability` |
| Security | Runtime + deployment | `--tools` allowlist, `tool_call` blocking in extensions, project trust | Permission policy, credential scoping, isolation of the Pi child | `security` |

## Integration rules

- **Pi native first.** Before building something in `ao_runtime`, check whether Pi does it (RPC commands, settings, extensions, MCP). The runtime orchestrates; it does not reimplement reasoning, tools, sessions or model access.
- **Process boundary is the contract.** The runtime depends only on the documented RPC protocol: [RPC](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/rpc.md), [commands](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/rpc-commands.md), [events](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/json.md), [extension UI](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/rpc-extension-ui.md). Framing: split stdout on LF only, read it continuously, never parse stderr as protocol.
- **Completion means `agent_settled`.** A successful `prompt` response only means accepted; `agent_end` can be followed by retries, compaction or queued work.
- **Explicit Pi resources.** The runtime launches Pi with an explicit agent directory, session directory, tool list and resource paths drawn from `agent/`. It never inherits the host's `~/.pi/agent` or picks up resources by accident.
- **Upstream upgrades are a version bump.** Pi is pinned in `pi/package-lock.json` and updated through reviewed Dependabot PRs.

## Repository-local agent resources

This repo ships development skills for coding agents in `.agents/skills/` (symlinked into `.claude/skills/`), plus `AGENTS.md`. Pi discovers `.agents/skills/` and `AGENTS.md` from its working directory up to the repository root. These are for the people and coding agents building this repo; they are not resources for the agent the runtime runs. The runtime must therefore keep them out of the agent it launches: use a working directory outside the repo or disable discovery, and leave them out of the Docker image.

## Open decisions

Each becomes an ADR once decided.

- **Configuration schema.** The shape of `agent.yaml`, and how it maps onto Pi CLI flags and settings.
- **Python extension contract.** How application code registers handlers, channels, schedules and integrations.
- **Python-authored tools.** MCP servers (Pi-native, language-independent) versus TypeScript Pi extensions only.
- **Bridge extension.** Whether the runtime ships a small TypeScript Pi extension for things RPC alone cannot do: injecting objectives into the system prompt (`before_agent_start`), gating tool calls on policy (`tool_call`), and raising approval requests.
- **State storage.** File-based (JSON/SQLite on a volume) versus pluggable backends.
- **Memory strategies.** Which strategies to support initially.
- **Communication protocol.** The first inbound/outbound channel, e.g. HTTP.
- **Async model.** `asyncio` throughout versus threads around the child process.
- **Deterministic testing.** How to run Pi with a scripted model in tests (Pi has a faux provider in `pi-ai`; exposing it over RPC needs an extension).
