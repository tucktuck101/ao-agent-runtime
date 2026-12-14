# Roadmap

Each milestone ends with something runnable and tested. Terms are defined in [GLOSSARY.md](../GLOSSARY.md). Targets come from [ADR-0015](adr/0015-load-target-team-tier-external-orchestration.md); the order is the maintainer's round-2 decision ([rebuttal ledger](reviews/rebuttal-ledger.md), decision 10). The design is in the [six specs](architecture.md).

The specs cite the earlier numbering (M2a, M2b, M3, M4, M4.5, M5, M6, M7). Read it as follows:

| Spec reference | Milestone here |
|---|---|
| M2a durable work | M2 |
| M2b always-on | M3 |
| M3 human-in-the-loop | M4 |
| M4 Extensions and MCP | M4 (effect tools, tool declarations, MCP hosts) and M5 (Extensions, skills) |
| M4.5 operations | M7 |
| M5 memory | M5 (Stage A) and M6 (Stages B to D) |
| M6 Objectives and threads, M7 packaging and examples | M8 |

| # | Milestone | Outcome |
|---|---|---|
| 0 | **Repository foundations** ✅ | Layout, tooling, docs, glossary, ADRs, research, adversarial review |
| 0.5 | **Design closure** | The exit criteria below hold |
| 1 | **Walking skeleton with n8n** | One agent, end to end through the real contract and the real platform core. See M1 |
| 2 | **Durable work** | Claim epochs and fencing, Incarnations, up to `max_concurrent_runs`, Session locks, crash and restart recovery, the side-effect journal, the outbox and delivery worker, workspace areas |
| 3 | **Always-on** | Schedules, intake rules, inbound Channel adapters, trust ceilings and signed provenance, the shared rate limiter; then the two-agent slice through the real contract |
| 4 | **Human-in-the-loop** | Both Human request kinds, Parked runs, operator principals, `ao approve`, the Relay, Exposure and sink decisions, Permits at the broker, effect tools and MCP hosting |
| 5 | **Factory slice** | Extensions and skills; a two-agent Software Factory slice run by n8n; Memory Stage A gated on a replay set taken from the slice |
| 6 | **Memory stages** | Stages B (semantic), C (Entities, graph, time), D (Observations, `reflect`), each gated on marginal gain |
| 7 | **Operations hardening** | Backup, checkpoints and restore, Recovery mode, erasure with lineage, upgrades, rotation, alerts, `reference` and `content` telemetry, the Run viewer, a load test at the ADR-0015 targets |
| 8 | **Objectives, threads, examples** | Objectives with protected `done_when`, keyed-thread **Session strategy**, the document store, packaged examples |
| Later | | Kubernetes (CloudNativePG, NetworkPolicies, ServiceAccount identity), replicas of one agent, **Sub-runs**, a web capability ([ADR-0017](adr/0017-brokered-egress-credential-broker-no-general-internet.md)), SSO for operators, quorum approvals, cross-deployment provenance |

## M0.5 exit criteria

M0.5 ships documents, measurements and spikes, not product code. It closes when every item holds; each has an owner artefact in the repository.

1. **Consistency.** The ADRs (0007, 0011, 0012, 0014, 0015 amended; 0016 to 0020 added; 0005, 0006, 0008, 0010 and 0013 replaced), `GLOSSARY.md`, `architecture.md`, `technical-decisions.md`, `data-store-requirements.md`, the READMEs and the module docstrings agree with the six specs. Each spec's list of edits for other documents is applied. A search for the retired terms (pgmq, per-agent data service, quarantine, $50 daily Budget default, `agent_id` row-level security, "no network" without the broker exception) finds only history.
2. **No hidden pending decision.** No spec contains an unresolved "Depends on pending decision" marker. Every row in a spec's "Open" table names the milestone that closes it or is recorded as accepted.
3. **Capacity model** at the ADR-0015 targets (500 Runs a day, about 20 calls per Run, 4 concurrent Runs, 10 Triggers a second, 20 agents): database connections and PgBouncer allocation, transactions per second, WAL and storage growth, backup size, slot containers and per-slot networks (about 100 for 20 agents), Docker address-pool use, provider rate limits, approvals per agent per day, and cost per Run at the assumed model price. Defaults the specs mark as proposals are confirmed or changed.
4. **Sandbox spike** passes the acceptance tests of [execution.md §8](design/execution.md) on Linux and on Docker Desktop for macOS: slot hardening, area gate permissions, per-slot internal networks, loss of the Harness connection kills tool processes, workspace freeze and atomic snapshot on the supported volume layout, and the DNS canary (a slot cannot resolve an external name).
5. **Broker spike** shows: provider SDKs reach their API through the tunnel listener (T10); git smart-HTTP, npm and pip work through reverse endpoints with a credential the runner never sees; a state-changing request is refused when the effect-trail write fails.
6. **Platform spike** shows with a real PgBouncer in transaction mode: one role per agent cannot reach another database (P3, including `hba` with `sameuser`); the transaction-mode lints pass; the Postgres major version and pgvector version are chosen on their merits, with CloudNativePG support recorded.
7. **Orchestrator spike** confirms the unverified details of [orchestration-and-operators.md](design/orchestration-and-operators.md): Kestra signature verification (test C21) and the n8n resume URL shape.
8. **Threat model**, a short document derived from [trust-and-egress.md §0.3](design/trust-and-egress.md), listing adversaries A1 to A6, the trusted computing base and the residual risks.
9. **M1 acceptance** is written as an executable scenario list before M1 starts.

## M1: walking skeleton with n8n

The smallest slice that touches every boundary of the real design, so later milestones add depth rather than new boundaries.

- Platform core: control database, one data service routing by agent credential, PgBouncer, `ao deploy` (database, PKI, secrets, migrations, schedule registration), the thin ingress gateway, the ledger writer, per-agent credentials with token exchange over TLS.
- Harness: faux and Anthropic providers; the agent loop with streamed events; **Sessions** with provenance on every entry; a per-Run **Budget** with durable reservations and attempt records (payload manifests for the Run viewer are stored from the start); secret scrubbing at the model boundary and before storage.
- Tool runner: slot containers with `read`/`write`/`bash`, scratch, no credentials; the broker with the tunnel and git read; the policy check by **Effect class**.
- Orchestrator contract: Trigger API with a correlation ID, the versioned `ao.result` schema, a signed webhook to n8n, `GET /v1/results/{correlation_id}`; an n8n router workflow (Pattern A).
- `ao run`; `metadata` telemetry; compose from day one; a CI integration job against a throwaway Postgres and PgBouncer.

Exit: n8n submits a correlated Trigger; the agent clones a repository through the broker, runs a command in a slot, and n8n receives a signed Result; a replayed Trigger returns the same Result; the faux-provider suite runs without Docker and the integration suite runs with it.

## M2 to M8: scope by milestone

- **M2 Durable work.** The Work item state machine, claim epochs and fencing, Incarnations, Session locks, admission by earliest deadline, restart recovery with suspects and solo crash counting, Parked-run storage, the journal and unknown state, the outbox and delivery worker, persistent areas with attach gates, scratch retention, shutdown drain, correlated crash-limit items landing `blocked`.
- **M3 Always-on.** Schedules fired by the data service, intake rules (dedup, coalescing, fair sharing, bounded queue, shedding), the HTTP and webhook Channel adapters in the gateway (generic signed webhook, GitHub, Slack) and polling connector containers, ceilings per ingress credential, signed provenance on Results, the shared provider rate limiter, optional daily Budgets with the Memory floor, `grants.yaml` validation in `ao deploy`. The two-agent slice through the real contract (n8n and a Kestra flow, C24) follows directly.
- **M4 Human-in-the-loop.** `approval` and `question` requests, Parked runs as a full state machine, individual operator principals, service credentials that cannot approve, `ao approve` and `ao answer`, the Slack Relay, Exposure, the sink decision table with "allow once" and "always allow" updating `egress.yaml`, Permits, effect tools, tool declarations with definition hashes, stdio MCP hosts and remote MCP through the broker, the approval-volume metric.
- **M5 Factory slice.** `setup(agent)` Extensions and skills; the Software Factory slice (coder, reviewer, security) orchestrated by n8n and a packaged compose; Memory Stage A (Run notes, `remember`/`forget`, BM25 keyword search in SQL, `search_sessions`) with its gate evaluated on a replay set taken from the slice, plus the funded real-model eval cap.
- **M6 Memory stages.** B, C and D, each applied to production only after the previous stage's gate decision is recorded; a stage that misses its gate ships off and is reported as not delivered. A memory-growth load test follows.
- **M7 Operations hardening.** Fleet backup, checkpoints, per-agent export and import, Recovery mode, the ledger replay, erasure across the platform with lineage and callbacks, N and N-1 upgrade tests in both directions, rotation and incident procedures, `reference` and `content` profiles, the Run viewer, alert rules, and a load test at the ADR-0015 targets that also measures approvals per agent per day.
- **M8 Objectives, threads, examples.** Objectives with JSON checklists, reviews and protected `done_when`; keyed-thread Session strategy; the per-agent document store; `examples/config-only` and `examples/custom-logic`; the packaged factory example; Docker packaging polish.
