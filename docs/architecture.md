# Architecture

How the [vision](vision.md) maps onto this repository, as revised by [ADR-0003](adr/0003-own-python-harness-pi-as-reference.md). Terms in **bold** are defined in [GLOSSARY.md](../GLOSSARY.md). Nothing is implemented yet; this document fixes the shape.

## Layers

| Layer | Owner | Location |
|---|---|---|
| **Application** | Developer, per project | `agent/` |
| **Harness** | This template | `src/ao_harness/` |

The **Harness** is an agent loop with the always-on capabilities built in, rather than a runtime wrapped around someone else's harness. [Pi](https://github.com/earendil-works/pi) is the reference architecture: when designing the agent loop, sessions, tools, skills, extensions or providers, look at how Pi solved it first, then design for always-on operation.

## Flow

```mermaid
flowchart LR
    subgraph Outside
        People
        Systems[External systems]
    end

    subgraph Harness[Harness process]
        Channels -->|Trigger| Triggers
        Scheduler -->|Trigger| Triggers
        Triggers -->|Work item| Queue[Work queue]
        Queue -->|one at a time| Loop[Agent loop: Run]
        Loop <--> Sessions
        Loop --> Policy[Tool policy] --> Tools
        Policy -->|needs approval| Human[Human requests]
        Human -->|park / resume| Queue
        Loop --> Providers
        Objectives --> Loop
        Extensions -.register.-> Channels & Triggers & Tools & Loop
    end

    Store[(SQLite)]
    LLM[LLM providers]
    MCP[MCP servers]

    People <--> Channels
    Systems <--> Channels
    Sessions & Queue & Objectives & Human & Scheduler --> Store
    Providers --> LLM
    Tools --> MCP
```

## Decisions

| Area | Decision | Module |
|---|---|---|
| Concurrency | One **Run** at a time per agent; concurrency comes from the queue: steer, follow up, priorities | `work`, `loop` |
| Async model | Plain `asyncio` | all |
| Providers | Own message/event model; adapters over official SDKs, Anthropic and OpenAI-compatible first; a scripted faux provider for tests ([ADR-0004](adr/0004-own-provider-interface-over-official-sdks.md)) | `providers` |
| Sessions | **Session strategy**, pluggable: a fresh **Session** per **Work item** by default, or keyed threads | `sessions` |
| State | One SQLite file for all durable state (Sessions, queue, schedules, Objectives, Human requests), behind a storage interface | `storage` |
| Extensibility | Pi-style `setup(agent)` **Extensions** in `agent/extensions/`, with installed packages via entry points later; Python tools are native, MCP servers are supported | `extensions`, `tools` |
| Configuration | `agent.yaml` validated with Pydantic v2; secrets come only from environment variables | `config` |
| Communication | A built-in HTTP **Channel** (FastAPI + uvicorn): Triggers in, status, Human requests, streamed output; the `ao` CLI client | `channels`, `cli` |
| Security | Layered tool isolation: confined subprocesses, scrubbed environment, a policy check on every call, approval when required, the container as the outer wall ([ADR-0005](adr/0005-layered-tool-isolation.md)) | `security`, `tools` |
| Human-in-the-loop | A **Human request** parks the Run; the answer arrives as a Work item that resumes it; expired requests use the configured default | `human` |
| Objectives | Standing goals with a status, agent-written progress notes and optional scheduled reviews; active ones go into every Run's system prompt | `objectives` |
| Scheduling | Own asyncio scheduler, `croniter` for parsing, last-fired times in SQLite, a missed-run policy per schedule | `scheduling` |
| Observability | JSON logs carrying Work item, Run and Session IDs; `/health`, `/ready`, `/status`; usage per Run; OpenTelemetry traces and metrics from the start (OTLP via `OTEL_*` environment variables) | `observability` |
| Testing | pytest + pytest-asyncio, test-first, end to end through the faux provider | `tests/` |

## agent.yaml (starting shape)

Field names get finalised in code.

```yaml
name: research-agent
model:
  provider: anthropic          # or openai / openai-compatible
  id: claude-sonnet-4-6
  thinking: medium
instructions: prompts/system.md
objectives:
  - id: track-topic
    statement: Track new papers on agent memory and summarise weekly
    review: "0 9 * * MON"
schedules:
  - id: morning-scan
    cron: "0 7 * * *"
    work: Scan sources for new items on active objectives
    missed: run-once           # or skip
sessions:
  strategy: per-work-item      # or thread (keyed)
tools:
  builtin: [read, write, edit, bash, web_fetch]
  deny: []
  require_approval: [bash]
  mcp_servers: {}
skills: skills/
extensions: [extensions/]
channels:
  http: { port: 8080 }
human_requests:
  default_timeout: 24h
  on_timeout: deny
```

## Repository-local agent resources

`.agents/skills/`, `.claude/skills/` and `AGENTS.md` are for people and coding agents developing this repo. They are not resources for agents the Harness runs, and must stay out of the Docker image.
