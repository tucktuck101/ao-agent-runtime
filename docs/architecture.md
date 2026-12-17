# Architecture

How the [vision](vision.md) maps onto this repository, as revised by [ADR-0003](adr/0003-own-python-harness-pi-as-reference.md). Terms in **bold** are defined in [GLOSSARY.md](../GLOSSARY.md). Nothing is implemented yet; this document fixes the shape and points to the detail.

Six specs hold the detail. Where this page and a spec differ, the spec wins; report the difference.

| Spec | Owns |
|---|---|
| [execution.md](design/execution.md) | Tool runner, per-slot private workspace areas and scratch, Work item states, fencing, admission, recovery, Parked runs |
| [memory.md](design/memory.md) | Staged Memory (A and B; C and D are Later), keyword search with `pg_textsearch`, scopes, deletion and erasure inside Memory |
| [operations.md](design/operations.md) | Per-Run budgets and accounting, migrations, token and secret operations, secret scrubbing, tool declarations, telemetry, `pukumahi inspect` |
| [data-platform.md](design/data-platform.md) | Topology, networks, listeners and credential kinds, quotas, delivery in the broker process, routing identity, backup and restore, erasure |
| [trust-and-egress.md](design/trust-and-egress.md) | Provenance, sink gating, approvals and their operation binding, trust across agents, the egress broker |
| [orchestration-and-operators.md](design/orchestration-and-operators.md) | Trigger API, Result, delivery protocol, operator principals and roles, Human request kinds, `grants.yaml` |

## Layers

| Layer | Owner | Location |
|---|---|---|
| **Application** | Developer, per project | `agent/` |
| **Harness** | This template | `src/pukumahi.harness/` |
| **Tool runner** | This template | `src/pukumahi.runner/`; one container per slot, no credentials |
| **Platform** | Platform operator, one per factory | `src/pukumahi.data/`; `deploy/platform/` once split out |

The **Harness** is an agent loop with the always-on capabilities built in, rather than a runtime wrapped around someone else's harness. [Pi](https://github.com/earendil-works/pi) is the reference architecture: when designing the agent loop, sessions, tools, skills, extensions or providers, look at how Pi solved it first, then design for always-on operation.

The **Platform** is shared by every agent of a factory ([ADR-0018](adr/0018-one-data-platform-per-factory.md)). An agent repository holds `agent/`, `agent.yaml`, `grants.yaml` and a compose fragment for its Harness and tool-runner slots. It starts no Postgres and no data service.

| Platform component | Role | Database credentials |
|---|---|---|
| `data-service` | One process, four listeners (agent, intake, operator, internal), each with its own network and token audience. Routes by the caller's credential to that agent's database. Domain operations, token exchange, blobs, schedules, Trigger intake and trust stamping, the erasure coordinator, backup jobs, the audited inspect API behind `pukumahi inspect` | Yes |
| Egress broker | Credential broker and egress proxy in one process, with the **delivery module** that sends outbox deliveries (signed Result callbacks). The only network route of tool runners and of the Harness's tunnel to its model provider (end-to-end TLS). Holds every effect credential and the callback signing secrets, applies the per-agent destination allowlist, enforces approvals | No |
| `postgres` | One Postgres, a database per agent plus `pukumahi_control`. PostgreSQL with pgvector and `pg_textsearch`; connections come straight from the data service's bounded per-agent pools | n/a |
| Ledger (M5), backup target | The ledger is an append-only record of erasures and security events outside every database. The backup target holds base backups, the WAL archive and copied blobs | n/a |

There is no connector container and no connection pooler. The orchestrator calls the data service's intake listener on its own network; Slack, GitHub and email are the orchestrator's business ([data-platform](design/data-platform.md) §3).

## Flow

```mermaid
flowchart LR
    subgraph Outside
        People[Operators]
        Orch[Orchestrator: n8n]
        LLM[LLM providers]
        Remote[Git, registries, callback receivers]
    end

    subgraph Agent[Per agent]
        subgraph Harness[Harness container, no inbound port]
            Claim[Claim under epoch] -->|up to max_concurrent_runs| Loop[Agent loop: Run]
            Loop <--> Sessions
            Loop --> Policy[Tool policy and sink check]
            Policy -->|needs approval| Human[Human request: park]
            Loop --> Providers
            Loop <--> Memory
            Objectives --> Loop
            Extensions -.register.-> Loop
        end
        Slots[Tool-runner slots<br/>private areas and scratch, no credentials]
    end

    subgraph Platform
        DS[data-service<br/>agent, intake, operator, internal listeners]
        BRK[egress broker<br/>credentials, allowlists, permits, delivery module]
        PG[(postgres: pukumahi_control and a database per agent)]
        LG[(ledger, M5)]
    end

    Orch -->|Trigger, correlation ID| DS
    People -->|pukumahi CLI and pukumahi run, principal token| DS
    Harness -->|scoped token| DS
    DS --> PG
    DS --> LG
    BRK -->|signed Result webhook| Orch
    Loop -->|control socket| Slots
    Slots -->|only route| BRK
    Harness -->|tunnel: provider hosts only| BRK
    BRK -->|authorise, log, delivery claim and completion| DS
    BRK --> Remote
    BRK --> LLM
```

A Trigger enters through the intake listener (or, for an operator, the operator API). The data service stamps trust from the credential's ceiling, binds the Trigger's correlation ID, and creates a Work item. The Harness claims it under an epoch, runs the loop, and ends with one **Result** (an **Outcome** plus typed fields and artefact references) written in the same transaction as the Work item's terminal state and its outbox rows. The broker's delivery module posts the Result to the registered callback; the orchestrator can also fetch it by correlation ID.

## Decisions

| Area | Decision | Detail |
|---|---|---|
| Concurrency | Up to `max_concurrent_runs` top-level **Runs** per agent (default 1; the capacity target is 4); one Run per **Session** at a time; each Run is bound to one tool-runner slot. Admission picks Session heads by priority class, then arrival order (FIFO), with per-source caps. **Sub-runs** come later. No replicas of one agent | [ADR-0015](adr/0015-load-target-team-tier-external-orchestration.md), [execution](design/execution.md) §3, §4 |
| Capacity targets | Per agent: 500 Runs a day, about 20 model calls per Run, 10,000 calls a day, 4 concurrent Runs, bursts of 10 Triggers a second. Per platform: up to 20 agents, each with its own provider key and provider-side limits. The per-Run cost cap is the only Budget in v1; a daily cap is Later. Verified by a capacity model and a load test | [ADR-0015](adr/0015-load-target-team-tier-external-orchestration.md), [operations](design/operations.md) §1 |
| Async model | Plain `asyncio` | all |
| Providers | Own message/event model; adapters over official SDKs, Anthropic and OpenAI-compatible first; a scripted faux provider for tests. Each model call is charged to the Run's Budget when it settles and is retried by the Harness, which honours 429 and `retry-after` with bounded backoff; `max_concurrent_runs` bounds load | [ADR-0004](adr/0004-own-provider-interface-over-official-sdks.md), [operations](design/operations.md) §1 |
| Sessions and Context | **Session strategy**, pluggable: a fresh **Session** per **Work item** by default, or keyed threads. The Session is the full append-only log (one audited redaction exception for erasure); a pluggable **Context policy** builds the **Context** from it. Every entry carries provenance and a **Trust level**. Context order: stable system prompt and tools first, the Session, then a changing "situation" block (Objectives, time, Budget left) in the latest message | [ADR-0016](adr/0016-trust-gates-sinks-provenance-on-every-entry.md) |
| State | All durable state lives in the platform ([ADR-0012](adr/0012-data-engine-postgres-pgvector.md)): PostgreSQL with pgvector and `pg_textsearch`, a database per agent, Session tables unpartitioned in v1. There is no queue extension: Work items, outbox rows and maintenance jobs are rows claimed with `SKIP LOCKED` under epochs and fencing. Content-addressed immutable blobs under per-agent namespaces on the data service's volume, S3-compatible later. Forward-only expand-only migrations with an additive API. Durable work stores the config version it was created under | [data-platform](design/data-platform.md), [operations](design/operations.md) §2 |
| Platform | One data service routes by agent credential to a database per agent, with a bounded connection pool, a connection limit and a byte quota per agent. The broker (with its delivery module) holds no database credentials. The data service never calls a model. No row-level security between agents (separate databases); routing is checked in layers. Kubernetes later: Deployments, CloudNativePG, NetworkPolicies | [ADR-0018](adr/0018-one-data-platform-per-factory.md), [ADR-0014](adr/0014-data-service-contract.md), [data-platform](design/data-platform.md) §1 to §4 |
| Recovery | Interrupted Runs resume from the Session log under **Incarnations** and **Epochs**, delivered at least once. Suspects are probed one at a time; crash limits count solo crashes. Tool calls with side effects are journalled; interrupted calls are marked unknown and never re-run automatically. After a restore the agent is in **Recovery mode** (fail closed; `agent_state.mode` is the one flag): every item that had started is blocked, queued items stay queued, and a blocked item is itself the operator's review, resolved with `pukumahi work unblock`, `retry` or `abandon` and `pukumahi recovery review`; only an operator or an erasure hold (which ends it `failed/erased`, or `cancelled/erased` for an item with no correlation ID) ends a blocked item | [ADR-0007](adr/0007-at-least-once-runs-with-side-effect-journal.md), [execution](design/execution.md) §3, §5 |
| Backup and restore | Zero pause: Postgres base backups plus a continuous WAL archive (point in time, RPO about 2 minutes) and continuous blob copy. No agent, Harness or runner is paused. After a restore the agent is in Recovery mode, open questions are held, every open or answered approval is invalidated, and persistent areas are wiped and re-created through slot tasks the Harness acknowledges. Restoring one agent is a logical export and import: import verifies the bundle manifest, restores into a new database, switches the agent to it at success and drops the old database after registration and replay (a failed import drops the new database and leaves the agent on the old one), and replays the agent's whole ledger. It restores the same agent on the same platform only, refuses a bundle whose platform ID or agent ID differs, mints no new credentials, and is refused while an erasure is unfinalised (no erasure starts while an agent is importing, and an importing agent answers 503). Deploy-loaded state is one list: price versions and egress config versions (with the tool declarations) are immutable and named by `deploy_current` pointers; schedules, `agent.yaml` Objectives and callbacks are rows keyed by logical ID with an `enabled` flag, and their runtime state (schedule suspension, no-progress count and last fire, Objective status and checklist, callback paused state and pending deliveries) lives on that row and survives. Restore and import bring all of it back with `enabled` cleared and no pointer current; only the deploy registration steps set what is current and enabled: import ends by re-running them, and `pukumahi recovery open` after a fleet restore requires that `pukumahi deploy` has run since. One `restore_pending` flag per agent is set whenever restore detection fires and cleared when the restore procedure completes (`pukumahi upgrade finish` is refused while any agent has it set); the data service resumes an interrupted procedure at start by rerunning its idempotent steps, so a restore interrupted or done outside `pukumahi restore` cannot open an agent early. Every restore and import mints a new opaque result-cursor generation, so stale cursors are refused. Backups keep deleted data until they expire (30 days); erasures and security records are re-applied after a restore from the ledger | [data-platform](design/data-platform.md) §5 |
| Intake | Every Trigger carries a **correlation ID** (`pukumahi run` mints one); each ID gets exactly one Result, and a known correlation ID with a different fingerprint gets `409`. The data service applies rate limits per Trigger source and a bounded queue. Overload is rejected at intake (429 with `Retry-After`); nothing accepted is later dropped. 202 when accepted, 200 for a duplicate, 503 with `Retry-After` when the service is busy. A `service` credential is bound to exactly one agent and may hold both intake and result-read rights; a Trigger carries no target agent, no trust declaration and no URL. Triggers come only from the orchestrator and from `pukumahi run`. Trigger submission sits outside the generic `Idempotency-Key` store: the permanent correlation binding is the idempotency. Steering a running Work item through keyed threads is Later | [orchestration](design/orchestration-and-operators.md) §2, [execution](design/execution.md) §4 |
| Budgets | Per Run (turns, cost, wall-clock time) and per call limits. Each model call is charged when it settles, with its Session entry, and the Run stops when spent reaches the cost cap, so overshoot is at most one call; a call interrupted by a crash is charged at its worst case during recovery ("unknown spend stays charged"). A daily cap, with reservation, reconciliation and the Memory-upkeep floor, is Later. A no-progress guard suspends a schedule after repeated Run-attributable failures (stop reasons `error`, `budget`, `no_progress`; not `erased`, cancels, TTL expiry or provider 429 exhaustion) and raises an operator alert event (resumed with `pukumahi schedule resume <id>`) | [operations](design/operations.md) §1 |
| Trust and sinks | Provenance on every entry. Trust never removes a tool and does not decide whether a credentialed action asks. There is no per-Run exposure level: everything a Run writes (Facts, Results, Memory items, Session-derived content) is `external`, and `operator` trust comes only from the operator surface (for example `pukumahi memory add`, or an operator Trigger's own input parts as stamped at intake). Effects are gated at **sinks** by per-agent destination allowlists in an operator-owned `egress.yaml`. Every credentialed action asks for approval unless the destination entry lists it in `auto_effects` (default empty). An approval binds the exact outbound operation: for a credentialed HTTP effect the tool sends only the operation reference and arguments, and the broker builds the outbound request itself (method, URL, body, a closed header set) from the canonical operation. The derivation is pure templating in the shared contracts module: the data service computes it when it creates the request, the broker recomputes it at send and refuses a send that differs. Reads on `http` and `http-json` hosts pass only on an operator's explicit `read_paths` allowlist (GET and HEAD; any body is dropped). An `admin` answering an approval chooses "allow once" (the default) or `always_allow` for the effect shape, which adds it to `auto_effects` as an audited, versioned config change; `always_allow` is never offered for destructive effects, skill installs or Objective approvals, which always ask. An ask that matches no declared routine effect shape is mandatory. Approval volume is a design metric: the target is under 5 avoidable approvals per agent per day in steady state (higher at first); mandatory asks (destructive actions, protected refs, new recipients, undeclared shapes) are reported separately | [ADR-0016](adr/0016-trust-gates-sinks-provenance-on-every-entry.md), [trust](design/trust-and-egress.md) §1 to §3 |
| Trust across agents | The trust ceiling is a function of the credential kind; an orchestrator (`service`) credential has a fixed ceiling of `external`. One agent's Result reaches the next as ordinary external content: there are no Results by reference. Triggers carry no trust declaration; the credential's ceiling is the stamp. Cross-platform provenance is Later | [trust](design/trust-and-egress.md) §4, [orchestration](design/orchestration-and-operators.md) §6 |
| Tool runner and egress | Tools run only in tool-runner slot containers, on every host (Docker always, no local mode). A slot is offline except for a link to the egress broker; it holds no credentials. The Harness holds only its own per-agent model-provider key and its data-service token, and reaches its provider through the broker's tunnel by default. Persistent workspace **areas** (declared in `agent.yaml`, one private copy per slot, persistent across that slot's Runs; an over-quota copy is reset) plus per-Run **scratch**, deleted when the Run ends. Populating an area (the first clone, or a refill after a reset) is a maintenance job outside Run budgets and the per-Run egress cap. `workspace.max_bytes` (default 120 GiB) bounds areas plus scratch, and `pukumahi deploy` refuses quotas that exceed it | [ADR-0020](adr/0020-tool-runner-offline-slot-containers.md), [ADR-0017](adr/0017-brokered-egress-credential-broker-no-general-internet.md), [execution](design/execution.md) §1, §2, [trust](design/trust-and-egress.md) §5 |
| Extensibility | Pi-style `setup(agent)` **Extensions** in `agent/extensions/` register tools and hooks. They run in the Harness with no network route except the broker's and cannot register inbound paths. Python tools are native. No server-side plugins; a per-agent document store for applications is Later. MCP is Later | [operations](design/operations.md) §5, [trust](design/trust-and-egress.md) §6 |
| Configuration | `agent.yaml` validated with Pydantic v2; secrets come only from environment variables or Docker secrets. Operator-owned files the agent cannot write: `grants.yaml`, `egress.yaml`, `tool-declarations.yaml`, `prices.yaml`. `pukumahi deploy`, run by an `admin` principal with their key (unattended CI deploy is Later), validates them, provisions the agent's database and credentials, runs expand migrations and registers schedules and Objectives. The one `agent.yaml` schema is [below](#agentyaml-starting-shape) | [operations](design/operations.md) §8, [data-platform](design/data-platform.md) §1.4 |
| Communication | The Harness opens no inbound port. The orchestrator uses the Trigger API and receives a signed **Result** webhook (Standard Webhooks), delivered at least once and complete on a 2xx, with `GET /v1/results/{correlation_id}` as fallback; artefacts are fetched with `GET /v1/artefacts/{id}` under the caller's bearer token and grant. Receivers keep the highest `result_seq` seen per Result, so a delayed full Result never replaces an erased one. The router follows Pattern A (event-driven). People use the `pukumahi` CLI, including `pukumahi inspect`; the orchestrator notifies them from the Results and events it receives, and v1 has no direct human delivery. Each Result carries an Outcome (nothing to report, report, alert, failed) | [ADR-0019](adr/0019-orchestrator-contract-and-operator-principals.md), [orchestration](design/orchestration-and-operators.md) §2 to §5 |
| Human-in-the-loop | Two **Human request** kinds. An `approval` gates an effect and is answered with `pukumahi approve` (`allow_once` or `deny` by an individual operator principal in the `approver` or `admin` role; `always_allow` only by an `admin`, and never for destructive effects, skill installs or Objective approvals); a `question` is answered with `pukumahi answer` by any `approver` or `admin` and is data, never authority; one cap bounds the open questions per agent. The orchestrator receives a `human_request.opened` event and may post a notice with the request ID, the command to run and the inspect reference (`pukumahi inspect <request_id>`). Three fixed operator roles: `viewer`, `approver`, `admin`. Service credentials never approve. Each approval is bound to the request, the approver and the exact operation, consumed once, and audited. The broker enforces it with a short-lived **Permit**. A parked Run resumes when the answer is recorded. Operator review of a blocked item is not a Human request; it uses `pukumahi work` and `pukumahi recovery review` | [ADR-0019](adr/0019-orchestrator-contract-and-operator-principals.md), [orchestration](design/orchestration-and-operators.md) §8, §9, [execution](design/execution.md) §6 |
| Objectives | Standing goals with a status, a JSON progress checklist and optional scheduled reviews, shown in the situation block. The agent only proposes completion; a `done_when` check confirms it (command, evaluator model, or human by default, completed with `pukumahi objective complete <id>`). An Objective the runtime creates needs operator approval; checklist entries from low-trust writers are labelled with their trust, not hidden and not held | [memory](design/memory.md) MEM-8.3 |
| Memory | Session text is the evidence, kept indefinitely; **Memory** is derived and re-derivable (not cheaply or deterministically): **Facts** first, with **Observations** and **Entities** arriving in the Later stages. Built in gated stages: A (Run notes, `remember`/`forget`, keyword search with `pg_textsearch`, `search_sessions`) and B (semantic, one embedding model per agent; changing it is a re-embedding backfill); C (Entities, graph, time) and D (Observations) are Later and their schema seams stay. A stage that misses its gate ships off and is reported as not delivered. Items carry scope and trust; everything a Run writes is `external`, labelled and quoted as data, not hidden, and a Run can `forget` or supersede only `external` items. The data service records the items each governed read returned in that read's `tool_result` Session entry, which the erasure cascade follows. Facts beyond the active cap are retired from retrieval and kept. Data stays hot; archival is Later. Deletion cascades along source links, with tombstones and a subject index. Humans edit Memory through the API and `pukumahi memory` with operator trust | [ADR-0011](adr/0011-memory-architecture.md), [memory](design/memory.md) |
| Erasure | Complete inside the platform, run as a reviewed loop over every agent: the subject index plus a complete streaming scan of each agent's retained content (including stash blobs), across the platform. Every pass scans all retained content of every registered agent, held or not, because the scan is read-only; an operator reviews the hits; only agents with confirmed hits are held, and in the hold transaction the confirmed set is revoked (erased Result form, deliveries paused, payloads unclaimable) and every non-terminal Run of those agents is cancelled (reason `erased`, with `effects_unknown` on the Result when effects may have started; the orchestrator may retry an `erased` item at once unless the Result carries `input_erased`, and a held agent queues the retry). Every erasure kind (subject, redaction, `--session`) holds the agent and cancels its Runs this way. The confirmed hits are purged and an agent's hold is released when its purge commits. Passes repeat. The loop ends when a review closes with no confirmed hit, every area copy on every agent has been reset (`area.reset` slot tasks that run when a slot is not `Bound`, acknowledged by the Harness; every hold also creates them for the held agent's slots) and every Run that was non-terminal when those tasks were created (at the first review's close; a fixed set) has ended (`pukumahi delete --force-cancel`, optionally `--agent <a>`, lets an admin cancel those Runs instead of waiting). Areas mirror upstream sources and also hold what Runs wrote: erasure resets the platform copies, and a later refill from an upstream that still holds the subject is new ingestion outside the erasure boundary, so the operator must erase upstream. `VACUUM`/`REINDEX` then run in the exempt `purge` slot and still gate `done`; the scan runs in its own `scan` slot. One erasure is active per platform and further requests queue; none starts while an agent is importing. Erasure jobs are data-service jobs that run in Recovery mode. Erasure requires the `admin` role and covers control-plane personal data (principal names, contacts, source addresses). The boundary is documented: backups until expiry (erasures are re-applied after a restore or import), orchestrator stores, upstream sources of areas, blobs the scan cannot read until the operator has deleted them or recorded why they stay, data already sent to model providers | [data-platform](design/data-platform.md) §6, [memory](design/memory.md) MEM-9 |
| Scheduling | Schedules are declared in `agent.yaml`, with one exception: an approved Objective (M8) may carry a review schedule. v1 has no runtime follow-ups and no schedule tools. The data service fires them (`SKIP LOCKED`, per-schedule time zones, a missed-run policy); `croniter` parses. After a restore, Recovery mode disables fires and the missed-run policy applies once an operator opens the agent | [data-platform](design/data-platform.md) §5, [execution](design/execution.md) §4 |
| Observability | JSON logs carrying Work item, Run and Session IDs. The Harness opens no inbound port: it heartbeats to the data service, which exposes readiness and status, and the Compose healthcheck is the exec command `pukumahi-harness health` reading local state. OpenTelemetry following the GenAI conventions, with no profile setting: every span carries its opaque entry and journal references for `pukumahi inspect`, and content never leaves through telemetry. `pukumahi inspect`, over the same audited operator API (read-only, per-operator, view-audited), shows exactly what was sent to and received from the provider; spans and `human_request.opened` carry an inspect reference (`pukumahi inspect <run_id>` or the request ID). There is no HTML viewer in v1; a web viewer with the approval page is Later. The rendered Prometheus alert rules are the primary operator path; `pukumahi deploy` warns when an agent can raise approvals but has no `events` callback | [operations](design/operations.md) §6 |
| Security of identity | A per-agent secret exchanged for short-lived tokens bound to the credential's generation and checked on every request; revocation takes effect on the next request. Credentials belong to a stable service principal per agent: rotation issues a new credential for the same principal, and ownership of correlations and results is by principal. Operators authenticate with an Ed25519 key pair: `pukumahi keygen` creates it on the operator's machine, an `admin` registers the public key with `pukumahi operator add`, and the CLI obtains each 15-minute operator token by sending one signed login assertion to the operator listener (`pukumahi-login/1`, platform ID, listener, key ID, issue time and a nonce; accepted within ±60 seconds; no stored row and no challenge round trip, so a replay inside the window is the documented residual). The CLI pins the platform ID per server (recorded by `pukumahi login --server` on first use, which prints the ID for confirmation, or from operator config), refuses to pin an ID already pinned to another server, and signs no assertion naming another ID. The token carries the key ID and every request checks that the key is still registered, so removing a key takes effect at once; disabling the principal is also immediate (its state is checked on every request). `pukumahi deploy` registers the bootstrap admin's key. There is no internal PKI or TLS on single-host Compose; TLS is required on every connection that crosses a host boundary (Kubernetes, remote Postgres, listeners published off-host, provider and egress traffic). Volume encryption instead of application-level encryption. Exact known secret values are scrubbed from workspace reads and tool arguments; patterns are detected and flagged there, and redacted in telemetry and logs | [ADR-0014](adr/0014-data-service-contract.md), [data-platform](design/data-platform.md) §3, §4.2, §4.7, [operations](design/operations.md) §3, §4, [orchestration](design/orchestration-and-operators.md) §8 |
| Testing | pytest + pytest-asyncio, test-first, never calling a real model in automated tests. Harness unit tests use the faux provider and recorded HTTP fixtures verified against the real data service; there is no in-memory storage fake. Integration tests run the real data service on a throwaway Postgres (testcontainers). `make check` is static (lint, typecheck); `make test` needs Docker and runs the suites, including the tool-runner conformance suite (Linux and Docker Desktop) and the wheel build. Real-model evals are limited to `pukumahi memory-bench` and a funded cap | `tests/` |

## agent.yaml (starting shape)

This is the one `agent.yaml` schema; specs link here and list only the keys they define. Field names get finalised in code. Every object is closed (`additionalProperties: false`), including nested objects in `result.fields`; `pukumahi deploy` rejects any object that is not. Operator-owned settings (grants, egress allowlists and credential records, tool declarations, prices) live in separate files the agent cannot write.

```yaml
name: coder
timezone: Europe/Berlin
model:
  provider: anthropic          # or openai / openai-compatible
  id: claude-sonnet-4-6
  thinking: medium
instructions: prompts/system.md
memory:
  model: claude-haiku-4-5      # extraction; defaults to model.id
  stages: { a: true, b: true }  # C and D are Later
  briefing: { semantic: false, external: include }   # external: include | omit external-derived items
  embedding:                   # optional; one model per agent (changing it re-embeds); without it the semantic channel is off
    provider: openai-compatible
    id: text-embedding-3-small
    endpoint_env: PUKUMAHI_EMBED_URL     # the API key is operator-owned platform configuration, not agent.yaml
triggers:
  sources:                     # the sources an orchestrator credential may submit
    cli: { }                   # `pukumahi run` submissions
    n8n-factory: { rate: { burst: 10, per_second: 2 } }
objectives:
  - id: track-topic
    statement: Track new papers on agent memory and summarise weekly
    review: "0 9 * * MON"
    done_when: { human: true }  # completed with `pukumahi objective complete`; or command: "...", or evaluator: "criteria"
budgets:                       # per Run; a daily cap is Later
  run: { max_turns: 40, max_cost_usd: 1.00, max_minutes: 30 }
  call: { max_output_tokens: 8192 }
  no_progress: { failed_runs_pause_after: 3 }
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
  areas:                       # one private copy per slot, persistent across that slot's Runs; an over-quota copy is reset
    repos/main: { max_bytes: 20GiB, populate: [git, clone, "https://git.example.com/org/repo.git", .] }   # populate is optional: fills an empty copy by a population job
    cache/pip:  { max_bytes: 5GiB }
  scratch: { max_bytes: 5GiB } # deleted when the Run ends
  max_bytes: 120GiB            # pukumahi deploy refuses area quotas x slots + scratch caps above this
tools:
  builtin: [read, write, edit, bash]   # run in tool-runner slots
  deny: []
  approval:                    # static policy by Effect class; sinks are gated by egress.yaml
    read: never
    workspace: never
    memory: never
    external: never            # credentialed effects ask unless egress.yaml lists them
    destructive: always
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
      tests:       { type: object, additionalProperties: false, required: [passed, failed], properties: { passed: { type: integer }, failed: { type: integer } } }
      needs_human: { type: boolean }
  artefacts:
    - { name: change.patch, media_types: [text/x-diff], required: false, max_bytes: 5MiB }
human_requests:
  default_timeout: 24h
  on_timeout: deny
telemetry:
  endpoint: https://otel.internal:4317
scrub: { entropy: off }        # off | keyed_only
```

`egress.yaml` (operator-owned) holds the hosts, effect credential records and per-agent destination entries; every credentialed action asks for approval until an operator lists its effect in a destination's `auto_effects`.

## Repository-local agent resources

`.agents/skills/`, `.claude/skills/` and `AGENTS.md` are for people and coding agents developing this repo. They are not resources for agents the Harness runs, and must stay out of the Docker image.
