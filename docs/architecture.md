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

    subgraph Runtime[Runtime environment: container / microVM]
        subgraph Harness[Harness process]
            Channels -->|Trigger| Triggers
            Scheduler -->|Trigger| Triggers
            Triggers -->|Work item| Queue[Work queue client]
            Queue -->|up to max_concurrent_runs| Loop[Agent loop: Run]
            Loop <--> Sessions
            Loop --> Policy[Tool policy] --> Tools
            Policy -->|needs approval| Human[Human requests]
            Human -->|park / resume| Queue
            Loop --> Providers
            Loop <--> Memory
            Objectives --> Loop
            Extensions -.register.-> Channels & Triggers & Tools & Loop
        end
        Workspace[(Workspace files)]
    end

    subgraph Data[Data layer]
        DataService[data-service: API + blobs]
        PG[(postgres: pgvector + pgmq)]
        DataService --> PG
    end

    LLM[LLM providers]
    MCP[MCP servers]

    People <--> Channels
    Systems <--> Channels
    Tools --> Workspace
    Sessions & Queue & Objectives & Human & Scheduler & Memory -->|scoped token, HTTP API| DataService
    Providers --> LLM
    Tools --> MCP
```

## Decisions

| Area | Decision | Module |
|---|---|---|
| Concurrency | Up to `max_concurrent_runs` top-level **Runs** per agent (default 1); one Run per **Session** at a time; a workspace area per Run; Budgets reserved before each call; steering targets a Run or Session. Fleets can share a store, with Work items claimed under leases ([ADR-0015](adr/0015-load-target-team-tier-external-orchestration.md)). **Sub-runs** later run in parallel inside a Run | `work`, `loop` |
| Async model | Plain `asyncio` | all |
| Providers | Own message/event model; adapters over official SDKs, Anthropic and OpenAI-compatible first; a scripted faux provider for tests ([ADR-0004](adr/0004-own-provider-interface-over-official-sdks.md)) | `providers` |
| Sessions and Context | **Session strategy**, pluggable: a fresh **Session** per **Work item** by default, or keyed threads. The Session is the full append-only log; a pluggable **Context policy** builds the **Context** from it (clear old tool results, compact, reset with handoff). Context order: stable system prompt and tools first, the Session, then a changing "situation" block (Objectives, time, Trust level, Budget left) in the latest message; cache-hit rate recorded | `sessions` |
| State | All durable state lives in the data layer ([ADR-0012](adr/0012-data-engine-postgres-pgvector-pgmq.md)): PostgreSQL 18 + pgvector (+ `pg_trgm`) for Sessions (partitioned by month), the journal, audit, the ledger, Objectives and Memory; [pgmq](https://github.com/pgmq/pgmq), installed as plain SQL, for a fixed set of queues (priority queues with aging, the visibility timeout as the lease, heartbeats, a lock row for one Run per Session); content-addressed immutable blobs on the data service's volume, S3-compatible later. Typed ports with adapters registered through entry points, a shared conformance suite, engine-owned forward-only migrations. Durable work stores the config version it was created under; on a mismatch, policy is re-checked and the work continues under the new config with a note. Details: [technical decisions](design/technical-decisions.md) | `storage`, `ao_data` |
| Data layer | A separate boundary ([ADR-0013](adr/0013-data-layer-boundary-zero-trust.md), [ADR-0014](adr/0014-data-service-contract.md)): `data-service` (versioned HTTP API of domain operations, blobs) and `postgres` on a private network only the data service can reach. Runtime environments hold no database credentials and exchange a bootstrap credential for short-lived tokens. Grants are deny-by-default, enforced by the service and by Postgres row-level security. The data layer never calls a model; memory maintenance runs in Harness processes. Maps onto a Deployment, a CloudNativePG Cluster and a NetworkPolicy in Kubernetes | `ao_data`, `storage`, `security` |
| Recovery | Interrupted Runs resume from the Session log, delivered at least once with dedup, and fail after N crashes. Tools with side effects are journalled; interrupted calls are marked unknown and never re-run automatically ([ADR-0007](adr/0007-at-least-once-runs-with-side-effect-journal.md)) | `lifecycle`, `work`, `tools` |
| Intake | Rules per Trigger source: dedup keys, coalescing within a debounce window, rate limits, and a bounded queue that sheds low-priority items. HTTP returns 202 when accepted, 200 for a duplicate, 429 when rate-limited | `triggers`, `work` |
| Budgets | **Budget** per Run (turns, cost, wall-clock time), per day (agent, Objective, schedule), and a no-progress guard; repeated failures pause the schedule and raise a Human request | `work`, `loop` |
| Extensibility | Pi-style `setup(agent)` **Extensions** in `agent/extensions/`, with installed packages via entry points later; Python tools are native, MCP servers are supported | `extensions`, `tools` |
| Configuration | `agent.yaml` validated with Pydantic v2; secrets come only from environment variables | `config` |
| Communication | A built-in HTTP **Channel** (FastAPI + uvicorn): Triggers in, status, Human requests, streamed output; the `ao` CLI client. Each Run ends with an **Outcome** (nothing to report, report, alert, failed); each Channel has a delivery policy per Outcome, digests included | `channels`, `cli` |
| Security | Layered tool isolation ([ADR-0005](adr/0005-layered-tool-isolation.md)). Every Work item carries a **Trust level** (operator, user, external) that gates tool policy, and untrusted content goes in delimited data blocks ([ADR-0006](adr/0006-trust-level-gates-tool-policy.md)). Approval rules target **Effect classes** (read, workspace, memory, external, destructive) and fail closed. No internet access: tool subprocesses have no network, and web tool interfaces return "under development" ([ADR-0008](adr/0008-no-internet-until-web-capability.md)). **Grants** to the Data layer live in an operator-owned `grants.yaml`, never in `agent.yaml` | `security`, `tools` |
| Human-in-the-loop | A **Human request** parks the Run; the answer arrives as a Work item that resumes it; expired requests use the configured default. Approvers are authenticated with roles; each answer is bound to the request ID, the approver and the hash of the exact tool-call arguments, consumed once atomically, and audited | `human`, `channels` |
| Objectives | Standing goals with a status, a JSON progress checklist and optional scheduled reviews, shown in the situation block. The agent only proposes completion; a `done_when` check confirms it (command, evaluator model, or human by default) | `objectives` |
| Memory | Session text is the evidence, kept indefinitely; **Memory** is a derived layer that can be rebuilt: **Facts**, **Observations** and **Entities**, written from **Run notes** and `remember` calls; four-channel recall (keyword, semantic, graph, time-based) merged with RRF; a scoped briefing plus `recall`/`reflect` tools; external Memory quarantined; deletion cascades along source links ([ADR-0010](adr/0010-memory-inherits-trust-external-quarantined.md), [ADR-0011](adr/0011-memory-architecture.md)). Humans edit Memory through the API and `ao memory`, with operator trust, overriding the agent's version (kept as superseded). The agent may propose skills; an operator approves them | `memory` |
| Scheduling | Own asyncio scheduler, `croniter` for parsing, last-fired times in the data layer, a missed-run policy per schedule | `scheduling` |
| Observability | JSON logs carrying Work item, Run and Session IDs; `/health`, `/ready`, `/status`; OpenTelemetry from the start, following the GenAI semantic conventions as fully as possible. Spans: Work item → Run → model calls, tool calls, Human requests, compactions; attributes include Trigger source, Trust level, config version, Budget used, cache hits, Outcome, stop reason and approver. Content capture and secret scrubbing are separate settings (defaults: both on) | `observability` |
| Testing | pytest + pytest-asyncio, test-first, never calling a real model in automated tests. Harness unit tests use the faux provider and an in-memory storage fake that passes the same client-contract tests as the real client; integration tests run the real data service against throwaway Postgres (testcontainers); the adapter conformance suite runs against every adapter. `make check` is static; `make test` needs Docker. Real-model evals are deferred, except `ao memory-bench` | `tests/` |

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
    done_when: { human: true }  # or command: "...", or evaluator: "criteria"
budgets:
  run: { max_turns: 40, max_cost_usd: 2.00, max_minutes: 30 }
  daily: { agent_usd: 20.00 }
  no_progress: { turns_without_tools: 5, failed_runs_pause_after: 3 }
schedules:
  - id: morning-scan
    cron: "0 7 * * *"
    work: Scan sources for new items on active objectives
    missed: run-once           # or skip
    budget: { daily_usd: 5.00 }
sessions:
  strategy: per-work-item      # or thread (keyed)
  context_policy: { clear_tool_results: true, compact_at: 0.7 }
tools:
  builtin: [read, write, edit, bash]
  deny: []
  approval:                    # by effect class; overridable per tool and Trust level
    read: never
    workspace: never
    memory: never
    external: ask
    destructive: always
  mcp_servers: {}
skills: skills/
extensions: [extensions/]
channels:
  http: { port: 8080 }
human_requests:
  default_timeout: 24h
  on_timeout: deny
telemetry:
  capture_content: true
  scrub_secrets: true
```

## Repository-local agent resources

`.agents/skills/`, `.claude/skills/` and `AGENTS.md` are for people and coding agents developing this repo. They are not resources for agents the Harness runs, and must stay out of the Docker image.
