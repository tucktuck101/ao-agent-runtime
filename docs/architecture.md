# Architecture

How the [vision](vision.md) maps onto this repository, as revised by [ADR-0003](adr/0003-own-python-harness-pi-as-reference.md) and the second adversarial review. Terms in **bold** are defined in [GLOSSARY.md](../GLOSSARY.md). Nothing is implemented yet; this document fixes the shape and points to the detail.

Six specs hold the detail. Where this page and a spec differ, the spec wins; report the difference.

| Spec | Owns |
|---|---|
| [execution.md](design/execution.md) | Tool runner, workspace areas and scratch, Work item states, fencing, admission, recovery, Parked runs |
| [memory.md](design/memory.md) | Staged Memory (A to D), BM25 in SQL, scopes and labels, deletion inside Memory |
| [operations.md](design/operations.md) | Budgets and accounting, rate limiter, migrations, TLS and credentials, secret scrubbing, tool declarations, telemetry profiles, the Run viewer |
| [data-platform.md](design/data-platform.md) | Topology, PgBouncer, quotas, listeners, gateway, delivery worker, routing identity, backup and restore, erasure, document store |
| [trust-and-egress.md](design/trust-and-egress.md) | Provenance, sink gating, approvals, ceilings and signed provenance, the egress broker, MCP servers |
| [orchestration-and-operators.md](design/orchestration-and-operators.md) | Trigger API, Result, delivery protocol, operator principals, Human request kinds, `grants.yaml` |

## Layers

| Layer | Owner | Location |
|---|---|---|
| **Application** | Developer, per project | `agent/` |
| **Harness** | This template | `src/ao_harness/` |
| **Tool runner** | This template | `src/ao_runner/`; one container per slot, no credentials |
| **Platform** | Platform operator, one per factory | `src/ao_data/`; `deploy/platform/` once split out |

The **Harness** is an agent loop with the always-on capabilities built in, rather than a runtime wrapped around someone else's harness. [Pi](https://github.com/earendil-works/pi) is the reference architecture: when designing the agent loop, sessions, tools, skills, extensions or providers, look at how Pi solved it first, then design for always-on operation.

The **Platform** is shared by every agent of a factory ([ADR-0018](adr/0018-one-data-platform-per-factory.md)). An agent repository holds `agent/`, `agent.yaml`, `grants.yaml` and a compose fragment for its Harness and tool-runner slots. It starts no Postgres and no data service.

| Platform component | Role | Database credentials |
|---|---|---|
| `data-service` | One process, three listeners (agent, operator, internal), each with its own network and token audience. Routes by the caller's credential to that agent's database. Domain operations, token exchange, blobs, schedules, Trigger intake and trust stamping, erasure and checkpoint coordinators, the ledger writer, the Run viewer | Yes |
| `ingress-gateway` | The only host-published port. Authenticates callers, applies limits, forwards with a signed assertion. Runs inbound **Channel** adapters for webhook sources (generic signed webhook, GitHub, Slack); signing secrets are held by the platform | No |
| Connector containers | Polling inbound sources (email, RSS). Credentials come from the broker; Triggers go in through an ingress credential with a trust ceiling. Further adapters are separate containers using the Trigger API, never code in the Harness | No |
| `delivery-worker` | Claims outbox rows, delivers signed callbacks and Channel messages to allowlisted recipients, acknowledges | No |
| Egress broker | Credential broker and egress proxy in one process. The only network route of tool runners and MCP hosts, and of the Harness's tunnel to its model provider. Holds every effect credential, applies the per-agent destination allowlist, enforces approvals | No |
| `pgbouncer`, `postgres` | One Postgres, a database per agent plus `ao_control`, behind a transaction-mode pooler. PostgreSQL with pgvector and `pg_trgm` | n/a |
| Ledger, backup target | An append-only, hash-chained record outside every database that survives restores; base backups, WAL archive, checkpoint bundles | n/a |

## Flow

```mermaid
flowchart LR
    subgraph Outside
        People[Operators and users]
        Orch[Orchestrator: n8n, Kestra]
        Senders[Webhook senders]
        LLM[LLM providers]
        Remote[Git, registries, Slack, remote MCP]
    end

    subgraph Agent[Per agent]
        subgraph Harness[Harness container, no inbound port]
            Triggers[Trigger intake client] -->|Work item| Claim[Claim under epoch]
            Claim -->|up to max_concurrent_runs| Loop[Agent loop: Run]
            Loop <--> Sessions
            Loop --> Policy[Tool policy and sink check]
            Policy -->|needs approval| Human[Human request: park]
            Loop --> Providers
            Loop <--> Memory
            Objectives --> Loop
            Extensions -.register.-> Loop
        end
        Slots[Tool-runner slots and MCP hosts<br/>areas and scratch, no credentials]
    end

    subgraph Platform
        GW[ingress-gateway<br/>Channel adapters]
        DS[data-service<br/>agent, operator, internal listeners]
        DW[delivery-worker]
        BRK[egress broker<br/>credentials, allowlists, permits]
        PB[pgbouncer] --> PG[(postgres: ao_control and a database per agent)]
        LG[(ledger)]
    end

    Orch -->|Trigger, correlation ID| GW
    Senders --> GW
    GW -->|signed assertion| DS
    People -->|ao CLI, principal token| DS
    Harness -->|scoped token| DS
    DS --> PB
    DS --> LG
    DW -->|claim, ack| DS
    DW -->|signed Result webhook| Orch
    Loop -->|control socket| Slots
    Slots -->|only route| BRK
    Harness -->|tunnel: provider hosts only| BRK
    BRK -->|authorise, log| DS
    BRK --> Remote
    BRK --> LLM
```

A Trigger enters through the gateway (or, for an operator, the operator API). The data service stamps trust from the ingress credential's ceiling, applies dedup and coalescing, and creates a Work item. The Harness claims it under an epoch, runs the loop, and ends with one **Result** (an **Outcome** plus typed fields, signed provenance and artefact references) written in the same transaction as the Work item's terminal state and its outbox rows. The delivery worker posts the Result to the registered callback; the orchestrator can also fetch it by correlation ID.

## Decisions

| Area | Decision | Detail |
|---|---|---|
| Concurrency | Up to `max_concurrent_runs` top-level **Runs** per agent (default 1; the capacity target is 4); one Run per **Session** at a time; each Run is bound to one tool-runner slot. Admission picks Session heads by earliest deadline with fair sharing across sources. **Sub-runs** come later. No replicas of one agent | [ADR-0015](adr/0015-load-target-team-tier-external-orchestration.md), [execution](design/execution.md) §3, §4 |
| Capacity targets | Per agent: 500 Runs a day, about 20 model calls per Run, 10,000 calls a day, 4 concurrent Runs, bursts of 10 Triggers a second. Per platform: up to 20 agents and a shared provider rate limiter. There is **no daily Budget by default**; an agent has no daily cap until `agent.yaml` sets one. Verified by a capacity model and a load test | [ADR-0015](adr/0015-load-target-team-tier-external-orchestration.md), [operations](design/operations.md) §1.14, §1.15 |
| Async model | Plain `asyncio` | all |
| Providers | Own message/event model; adapters over official SDKs, Anthropic and OpenAI-compatible first; a scripted faux provider for tests. Model calls are reserved against the Budget as attempts, retried by the Harness, and limited by the platform's shared rate limiter | [ADR-0004](adr/0004-own-provider-interface-over-official-sdks.md), [operations](design/operations.md) §1 |
| Sessions and Context | **Session strategy**, pluggable: a fresh **Session** per **Work item** by default, or keyed threads. The Session is the full append-only log; a pluggable **Context policy** builds the **Context** from it. Every entry carries provenance and a **Trust level**. Context order: stable system prompt and tools first, the Session, then a changing "situation" block (Objectives, time, Budget left) in the latest message | [ADR-0016](adr/0016-trust-gates-sinks-provenance-on-every-entry.md) |
| State | All durable state lives in the platform ([ADR-0012](adr/0012-data-engine-postgres-pgvector.md)): PostgreSQL with pgvector and `pg_trgm`, a database per agent, Sessions partitioned by month. There is no queue extension: Work items, outbox rows and maintenance jobs are rows claimed with `SKIP LOCKED` under epochs and fencing. Content-addressed immutable blobs under per-agent namespaces on the data service's volume, S3-compatible later. Forward-only migrations in expand, online and contract phases. Durable work stores the config version it was created under | [data-platform](design/data-platform.md), [operations](design/operations.md) §2 |
| Platform | One data service routes by agent credential to a database per agent behind PgBouncer, with a connection allocation, byte quota and monitoring per agent. The gateway and delivery worker hold no database credentials. The data service never calls a model. No row-level security between agents (separate databases); routing is checked in four layers. Kubernetes later: Deployments, CloudNativePG, NetworkPolicies | [ADR-0018](adr/0018-one-data-platform-per-factory.md), [ADR-0014](adr/0014-data-service-contract.md), [data-platform](design/data-platform.md) §1 to §4 |
| Recovery | Interrupted Runs resume from the Session log under **Incarnations** and **Epochs**, delivered at least once. Suspects are probed one at a time; crash limits count solo crashes. Tool calls with side effects are journalled; interrupted calls are marked unknown and never re-run automatically. After a restore the agent is in **Recovery mode** (fail closed) and every unfinished Work item is blocked for operator review | [ADR-0007](adr/0007-at-least-once-runs-with-side-effect-journal.md), [execution](design/execution.md) §3, §5 |
| Backup and restore | Fleet-wide: base backups plus WAL archive, and a **Checkpoint** every few hours inside a bounded pause (at most about two minutes) that aligns the WAL restore point, workspace snapshots and blob manifests. Restores go to a checkpoint or a point in time; restoring one agent is a logical export and import. The **Ledger** outside the databases replays erasures, revocations and consumed approvals. Backups keep deleted data until they expire (30 days) | [data-platform](design/data-platform.md) §5 |
| Intake | The data service applies rules per Trigger source: dedup keys, coalescing in a debounce window, rate limits, a bounded queue that sheds low-priority items. 202 when accepted, 200 for a duplicate, 429 or 503 with `Retry-After`. A Trigger may carry a **correlation ID**; Triggers with different IDs are never merged; each ID gets exactly one Result | [orchestration](design/orchestration-and-operators.md) §2, [execution](design/execution.md) §4 |
| Budgets | Per Run (turns, cost, wall-clock time) and per call limits, enforced by reservations before every model call (`max_tokens` is derived from the remaining Budget). A daily cap exists only if configured, per agent, Objective or schedule. A protected floor (10% of the daily Budget, when one is set) funds Memory upkeep. A no-progress guard pauses a schedule after repeated failures and raises a Human request | [operations](design/operations.md) §1 |
| Trust and sinks | Provenance on every entry. Trust never removes a tool: it feeds the Run's **Exposure** (the lowest trust it has been shown), which labels Memory and sets Result trust but does not decide whether a credentialed action asks. Effects are gated at **sinks** by per-agent destination allowlists in an operator-owned `egress.yaml`. Every credentialed action asks for approval unless the destination entry lists it in `auto_effects` (default empty), whether or not the Run has seen external content. The approver chooses "allow once" (the default) or "always allow", which adds the effect to `auto_effects` as an audited, versioned config change; "always allow" is never offered for classes in `egress.always_allow_forbidden` (default `[destructive]`) and a relay can only allow once. Approval volume (target: under 5 per agent per day in steady state; higher at first) is a design metric | [ADR-0016](adr/0016-trust-gates-sinks-provenance-on-every-entry.md), [trust](design/trust-and-egress.md) §1 to §3 |
| Trust across agents | A trust ceiling per ingress credential (an orchestrator defaults to `external`). Results carry provenance signed by the producing agent's platform; the receiver takes the minimum of the signed trust and the credential's ceiling. Triggers can only declare lower trust | [trust](design/trust-and-egress.md) §4, [orchestration](design/orchestration-and-operators.md) §6 |
| Tool runner and egress | Tools run only in tool-runner slot containers, on every host (Docker always, no local mode). A slot is offline except for a link to the egress broker; it holds no credentials. The Harness holds only its model-provider key and data-service token and reaches its provider through the broker's tunnel by default. Persistent workspace **areas** (declared in `agent.yaml`, one writer at a time, provenance per area) plus per-Run **scratch** kept 24 hours. stdio MCP servers run in their own hardened containers; remote MCP goes through the broker. Web tools return "under development" | [ADR-0020](adr/0020-tool-runner-offline-slot-containers.md), [ADR-0017](adr/0017-brokered-egress-credential-broker-no-general-internet.md), [execution](design/execution.md) §1, §2, [trust](design/trust-and-egress.md) §5, §6 |
| Extensibility | Pi-style `setup(agent)` **Extensions** in `agent/extensions/` register tools, hooks, schedules and outbound delivery formats (through the delivery worker's declared templates). They run in the Harness with no network route except the broker's. Extensions cannot register inbound Channels. Python tools are native; MCP servers are declared by the operator and pinned. No server-side plugins: applications get a scoped per-agent document store | [operations](design/operations.md) §5, [data-platform](design/data-platform.md) §7 |
| Configuration | `agent.yaml` validated with Pydantic v2; secrets come only from environment variables or Docker secrets. Operator-owned files the agent cannot write: `grants.yaml`, `egress.yaml`, `tool-declarations.yaml`, `providers.yaml`, `prices.yaml`. `ao deploy` validates them, provisions the agent's database and credentials, runs expand migrations and registers schedules and Objectives | [operations](design/operations.md) §8, [data-platform](design/data-platform.md) §1.4 |
| Communication | The Harness opens no inbound port. Inbound Channels are adapters in the ingress gateway (webhook sources) or connector containers (polling sources); the orchestrator uses the Trigger API and receives a signed **Result** webhook with `GET /v1/results/{correlation_id}` as fallback, plus signed, expiring artefact links. People use the `ao` CLI or a **Relay** (a Slack app) through the operator API. Each Result carries an Outcome (nothing to report, report, alert, failed); Channels have a delivery policy per Outcome, and human notification policy never suppresses a machine Result | [ADR-0019](adr/0019-orchestrator-contract-and-operator-principals.md), [orchestration](design/orchestration-and-operators.md) §2 to §5 |
| Human-in-the-loop | Two **Human request** kinds. An `approval` gates an effect and is answered only by an individual operator principal holding the approve right; a `question` is answered by the addressed user and is data, never authority. Service credentials never approve. Each approval is bound to the request, the approver, the effect identity and the argument hash, consumed once, and audited. The broker enforces it with a short-lived **Permit**. A parked Run resumes when the answer is recorded | [ADR-0019](adr/0019-orchestrator-contract-and-operator-principals.md), [orchestration](design/orchestration-and-operators.md) §8, §9, [execution](design/execution.md) §6 |
| Objectives | Standing goals with a status, a JSON progress checklist and optional scheduled reviews, shown in the situation block. The agent only proposes completion; a `done_when` check confirms it (command, evaluator model, or human by default). An Objective the runtime creates needs operator approval; checklist entries from low-trust writers are held for review | [memory](design/memory.md) MEM-8.3 |
| Memory | Session text is the evidence, kept indefinitely; **Memory** is derived and re-derivable (not cheaply or deterministically): **Facts**, **Observations**, **Entities**. Built in gated stages: A (Run notes, `remember`/`forget`, BM25 keyword search in SQL, `search_sessions`), B (semantic), C (Entities, graph, time), D (Observations, `reflect`). A stage that misses its gate ships off and is reported as not delivered. Items carry scope, confidentiality labels and trust; external-derived items are labelled and quoted as data, not hidden. Deletion cascades along source links, with tombstones and a subject index. Humans edit Memory through the API and `ao memory` with operator trust | [ADR-0011](adr/0011-memory-architecture.md), [memory](design/memory.md) |
| Erasure | Complete inside the platform: every agent database, blobs, archived partitions and workspace files (found through the subject index and an operator-reviewed sweep). **Lineage IDs** on Results and artefacts cascade erasure to every agent that received derived content, and an `erasure` event goes to registered callbacks. The boundary is documented: backups until expiry (with replay), orchestrator stores, the `content` telemetry profile, data already sent to model providers | [data-platform](design/data-platform.md) §6, [memory](design/memory.md) MEM-9 |
| Scheduling | The data service fires schedules (`SKIP LOCKED`, per-schedule time zones, a missed-run policy); `croniter` parses. Fire records and dedup keys also go to the ledger so they survive a restore | [data-platform](design/data-platform.md) §5.7, [execution](design/execution.md) §4 |
| Observability | JSON logs carrying Work item, Run and Session IDs; `/health`, `/ready`, `/status`. OpenTelemetry following the GenAI conventions, with three profiles: `metadata` (default), `reference` (IDs only; content is fetched through the viewer or `ao inspect`) and `content` (opt-in; exported content is outside the deletion, grant and backup boundary, and startup warns). A read-only, per-operator, view-audited Run viewer on the data service shows exactly what was sent to and received from the provider. Alert rules are rendered by `ao deploy` | [operations](design/operations.md) §6 |
| Security of identity | Compose identity is a per-agent secret exchanged over TLS for short-lived tokens bound to the credential's generation and checked on every request. Revocation takes effect on the next request and is written to the ledger first. TLS on every connection (the `CONNECT` request line on the isolated broker network is the accepted cleartext exception; the tunnelled TLS is end to end). Volume encryption instead of application-level encryption. Secrets are scrubbed before the model sees them and before storage | [ADR-0014](adr/0014-data-service-contract.md), [operations](design/operations.md) §3, §4 |
| Testing | pytest + pytest-asyncio, test-first, never calling a real model in automated tests. Harness unit tests use the faux provider and an in-memory storage fake that passes the same client-contract tests as the real client. Integration tests run the real data service against a throwaway Postgres with a real PgBouncer (testcontainers). The tool-runner conformance suite runs on Linux and Docker Desktop. The adapter and storage conformance suites run against every adapter. `make check` is static; `make test` needs Docker. Real-model evals are limited to `ao memory-bench` and a funded cap | `tests/` |

## agent.yaml (starting shape)

Field names get finalised in code. Operator-owned settings (grants, egress allowlists, tool declarations, provider limits, prices) live in separate files the agent cannot write.

```yaml
name: coder
timezone: Europe/Berlin
model:
  provider: anthropic          # or openai / openai-compatible
  id: claude-sonnet-4-6
  thinking: medium
embedding:                     # optional; without it the semantic channel is off
  provider: openai-compatible
  id: text-embedding-3-small
  endpoint_env: AO_EMBED_URL
memory:
  model: claude-haiku-4-5      # extraction and consolidation; defaults to model.id
  stages: { a: true, b: true, c: false, d: false }
  briefing: { external: include }   # include | omit external-derived items in the briefing
instructions: prompts/system.md
objectives:
  - id: track-topic
    statement: Track new papers on agent memory and summarise weekly
    review: "0 9 * * MON"
    done_when: { human: true }  # or command: "...", or evaluator: "criteria"
budgets:                       # no daily cap unless you set one
  run: { max_turns: 40, max_cost_usd: 0.50, max_minutes: 30 }
  call: { max_output_tokens: 8192 }
  # daily: { agent_usd: 50.00 }   # opt-in hard cap
  memory: { floor_pct: 10 }    # applies when a daily cap is set
  no_progress: { turns_without_tools: 5, failed_runs_pause_after: 3 }
schedules:
  - id: refresh-main
    cron: "0 7 * * *"
    work: Refresh the main clone
    missed: run-once           # or skip
sessions:
  strategy: per-work-item      # or thread (keyed)
  context_policy: { clear_tool_results: true, compact_at: 0.7 }
max_concurrent_runs: 4
workspace:
  areas:
    repos/main: { max_bytes: 20GiB, sharing: shared-read, park: release }
    cache/pip:  { max_bytes: 5GiB, sharing: exclusive }
  scratch: { max_bytes: 5GiB, retention: 24h }
  max_bytes: 80GiB
  attach:                      # which Runs get which areas
    default: []                # scratch only
    sources:
      github-webhook: [ { area: repos/main, mode: ro }, { area: cache/pip, mode: rw } ]
    schedules:
      refresh-main: [ { area: repos/main, mode: rw } ]
tools:
  builtin: [read, write, edit, bash]   # run in tool-runner slots
  deny: []
  undeclared: withhold         # or ask
  approval:                    # static policy by Effect class; sinks are gated by egress.yaml
    read: never
    workspace: never
    memory: never
    external: never            # credentialed effects ask unless egress.yaml lists them
    destructive: always
  mcp_servers:
    github-mcp: { transport: stdio, pin: { kind: image_digest, value: "sha256:..." } }
skills: skills/
extensions: [extensions/]
result:                         # orchestrator contract: the typed fields of every Result
  require: true
  summary: { max_chars: 2000 }
  fields:                      # JSON Schema subset, closed
    type: object
    additionalProperties: false
    required: [branch, tests, needs_human]
    properties:
      branch:      { type: string, maxLength: 120 }
      tests:       { type: object, required: [passed, failed], properties: { passed: { type: integer }, failed: { type: integer } } }
      needs_human: { type: boolean }
  artefacts:
    - { name: change.patch, media_types: [text/x-diff], required: false, max_bytes: 5MiB }
human_requests:
  default_timeout: 24h
  on_timeout: deny
docs:                          # per-agent document store; created by an operator in grants.yaml
  collections: []
telemetry:
  profile: metadata            # metadata | reference | content
  endpoint: https://otel.internal:4317
  viewer_base_url: https://ao.example.internal
scrub: { entropy: off }        # off | keyed_only
```

`egress.yaml` (operator-owned) holds the hosts, credential records and per-agent destination entries; every credentialed action asks for approval until an operator lists its effect in a destination's `auto_effects`.

## Repository-local agent resources

`.agents/skills/`, `.claude/skills/` and `AGENTS.md` are for people and coding agents developing this repo. They are not resources for agents the Harness runs, and must stay out of the Docker image.
