# Roadmap

Each milestone ends with something runnable and tested. Terms are defined in [GLOSSARY.md](../GLOSSARY.md). Targets come from [ADR-0015](adr/0015-load-target-team-tier-external-orchestration.md). The design is in the [six specs](architecture.md).

| # | Milestone | Outcome |
|---|---|---|
| 0 | **Repository foundations** ✅ | Layout, tooling, docs, glossary, ADRs, research, adversarial review |
| 0.5 | **Design closure** (in progress) | The exit criteria below hold |
| 1 | **Walking skeleton with n8n** | One agent, end to end through the real contract and the real platform core, without outbox or delivery. See M1 |
| 2 | **Durable work** | Claim epochs and fencing, Incarnations, up to `max_concurrent_runs`, Session locks, crash and restart recovery, the side-effect journal, the outbox and delivery module in the broker with Standard Webhooks signing, private per-slot workspace areas |
| 3 | **Always-on** | Schedules, intake rules, trust ceilings and `attested_result` parts |
| 4 | **Human-in-the-loop** | Both Human request kinds, Parked runs, operator principals and roles, `ao approve`, the Relay, Exposure and sink decisions, operation-bound Permits at the broker, effect tools; then the two-agent slice through the real contract (C24) |
| 5 | **Factory slice** | Extensions and skills; a two-agent Software Factory slice (coder and reviewer) run by n8n; Memory Stage A gated on a replay set taken from the slice |
| 6 | **Memory stages** | Stages B (semantic), C (Entities, graph, time), D (Observations, `reflect`), each gated on marginal gain |
| 7 | **Operations hardening** | Zero-pause backup and restore, Recovery mode, the ledger (erasures and security records), erasure with the complete scan and Run fencing, upgrades, credential rotation, alerts, the `reference` telemetry profile, the Run viewer, a load test at the ADR-0015 targets |
| 8 | **Objectives, threads, examples** | Objectives with protected `done_when`, keyed-thread **Session strategy**, the document store, packaged examples (including a security agent in the factory example) |
| Later | | See [Later](#later) |

## M0.5 exit criteria

M0.5 ships documents, measurements and spikes, not product code. It closes when every item holds; each has an owner artefact in the repository.

1. **Consistency.** The ADRs, `GLOSSARY.md`, `architecture.md`, `technical-decisions.md`, `data-store-requirements.md`, the READMEs and the module docstrings agree with the six specs. Each spec's list of edits for other documents is applied. A search for the retired terms (pgmq, per-agent data service, quarantine, a default daily Budget, `agent_id` row-level security, "no network" without the broker exception, PgBouncer, ingress gateway, signed provenance, lineage IDs, confidentiality labels, fleet Checkpoint, shared provider rate limiter) finds only history and [Later](#later).
2. **No hidden pending decision.** No spec contains an unresolved "Depends on pending decision" marker. Every row in a spec's "Open" table names the milestone that closes it or is recorded as accepted.
3. **Capacity model** at the ADR-0015 targets (500 Runs a day, about 20 calls per Run, 4 concurrent Runs, 10 Triggers a second, 20 agents): database connections and per-agent pool allocation, transactions per second, WAL and storage growth, backup size, slot containers and per-slot networks (about 100 for 20 agents), Docker address-pool use, per-agent provider limits, approvals per agent per day, and cost per Run at the assumed model price. Defaults the specs mark as proposals are confirmed or changed.
4. **Sandbox spike** passes the acceptance tests of [execution.md §8](design/execution.md) on Linux and on Docker Desktop for macOS: slot hardening, per-slot private areas, per-slot internal networks, loss of the Harness connection kills tool processes (including the reaper under a full PID cgroup), and the DNS canary (a slot cannot resolve an external name). It includes **Docker Desktop isolated gateway mode**: with `com.docker.network.bridge.gateway_mode_ipv4=isolated` and `internal: true` on Docker Engine 28+, the bridge has no host address and no host service is reachable ([trust-and-egress.md §5.2](design/trust-and-egress.md)); the result decides what the macOS development setup supports.
5. **Broker spike** shows: provider SDKs reach their API through the tunnel listener; git smart-HTTP, npm and pip work through reverse endpoints with a credential the runner never sees; a state-changing request is refused when the effect-trail write fails.
6. **Platform spike** shows: one role per agent cannot reach another database (P3); the transaction-scope lint passes; per-agent pools and `CONNECTION LIMIT` hold under the capacity model's connection counts; the Postgres major version and pgvector version are chosen on their merits, with CloudNativePG support recorded.
7. **Search spike** measures `pg_textsearch` filtered-query latency and deletion behaviour on the replay set ([memory.md MEM-2.6](design/memory.md)). If it fails, Postgres built-in full-text ranking is used behind the same seam ([TD-25](design/technical-decisions.md)).
8. **Orchestrator spike** confirms the unverified details of [orchestration-and-operators.md](design/orchestration-and-operators.md): Standard Webhooks signature verification in n8n and Kestra (test C21).
9. **Threat model**, a short document derived from [trust-and-egress.md §0.3](design/trust-and-egress.md), listing adversaries A1 to A6, the trusted computing base and the residual risks.
10. **M1 acceptance** is the scenario list in M1 below; it becomes executable tests before M1 starts.

## M1: walking skeleton with n8n

The smallest slice that touches every boundary of the real design, so later milestones add depth rather than new boundaries.

- **Platform core:** control database, one data service routing by agent credential to a database per agent, `ao deploy` (roles, database, secrets, migrations, schedule registration), per-agent credentials with token exchange.
- **Harness:** the faux provider and one real provider; the agent loop with streamed events; **Sessions** with provenance on every entry; a per-Run **Budget** with durable reservations and attempt records; secret scrubbing at the model boundary and before storage.
- **Tool runner:** one tool slot with its supervisor and `read`/`write`/`bash`, scratch, no credentials; the broker with the tunnel plus one git-read path; the policy check by **Effect class**.
- **Orchestrator contract:** n8n submits a Trigger with a correlation ID on the intake listener and reads the Result by `GET /v1/results/{correlation_id}`; the versioned `ao.result` schema.
- **Operator CLI:** `ao run` submits a Trigger as an operator principal ([orchestration-and-operators.md](design/orchestration-and-operators.md) owns it).
- `metadata` telemetry; compose from day one; a CI integration job against a throwaway Postgres.
- **Interfaces carry `incarnation_id` and `epoch` from the start**, with trivial values (a single incarnation, epoch 1). M2 adds depth, not fields.

Not in M1: outbox, delivery, webhook signing, the ledger, an ingress gateway, any rate limiter.

**M1 acceptance scenarios** (each becomes an executable test):

1. n8n submits a correlated Trigger with a `service` credential; the agent clones a repository through the broker's git-read path, runs a command in the slot, and n8n reads the Result by `GET` with the typed fields of the declared schema.
2. A replayed Trigger with the same correlation ID returns the same Result and creates no second Run.
3. The Trigger's trust is stamped from the credential's ceiling; a declared trust can only lower it.
4. A credential for agent A cannot submit to, read from or reach the database of agent B.
5. `ao run` submits a Trigger as an operator principal and the Result is readable with `ao results`.
6. A slot holds no credential and has no route except the broker: a direct connection and an external DNS lookup both fail; a destination not on the allowlist is refused by the broker; a state-changing git request is refused.
7. A Run stops when its per-Run cost cap is reached; reservations are made before each model call and an unknown-spend attempt stays charged.
8. A known secret value in a tool result reaches neither the model nor the stored Session.
9. Every client request and database write carries `incarnation_id` and `epoch`; a request with a wrong epoch is refused.
10. The Harness opens no inbound port; the faux-provider suite runs without Docker and the integration suite runs with it.

## M2 to M8: scope by milestone

- **M2 Durable work.** The Work item state machine, claim epochs and fencing with real depth behind the M1 fields, Incarnations, Session locks, admission by earliest deadline, restart recovery with suspects and solo crash counting, Parked-run storage, the journal and unknown state, the outbox and the delivery module in the broker with Standard Webhooks signing, private per-slot persistent areas, scratch retention, shutdown drain, correlated crash-limit items landing `blocked`.
- **M3 Always-on.** Schedules fired by the data service, intake rules (dedup, coalescing, fair sharing, bounded queue, shedding), ceilings per `service` credential, `attested_result` Trigger parts resolved by the data service, `grants.yaml` validation in `ao deploy`.
- **M4 Human-in-the-loop.** `approval` and `question` requests, Parked runs as a full state machine, individual operator principals with the roles `viewer`, `approver` and `admin`, service credentials that cannot approve, `ao approve` and `ao answer`, the Slack Relay, Exposure, the sink decision table with "allow once" and "always allow" updating `egress.yaml`, Permits bound to the exact operation digest, effect tools, tool declarations with definition hashes, the approval-volume metric. The two-agent slice through the real contract (n8n and a Kestra flow, C24) follows directly, because it needs a relayed approval.
- **M5 Factory slice.** `setup(agent)` Extensions and skills; the Software Factory slice (coder and reviewer) orchestrated by n8n and a packaged compose; Memory Stage A (Run notes, `remember`/`forget`, keyword search with `pg_textsearch`, `search_sessions`) with its gate evaluated on a replay set taken from the slice, plus the funded real-model eval cap.
- **M6 Memory stages.** B, C and D, each applied to production only after the previous stage's gate decision is recorded; a stage that misses its gate ships off and is reported as not delivered. A memory-growth load test follows.
- **M7 Operations hardening.** Base backups, the WAL archive and blob copy, per-agent export and import, Recovery mode, the ledger of erasures and security records and its replay, erasure across the platform (subject index, complete scan, Run fencing), N and N-1 upgrade tests, rotation and incident procedures, the `reference` profile, the Run viewer, alert rules, and a load test at the ADR-0015 targets that also measures approvals per agent per day.
- **M8 Objectives, threads, examples.** Objectives with JSON checklists, reviews and protected `done_when`; keyed-thread Session strategy; the per-agent document store; `examples/config-only` and `examples/custom-logic`; the packaged factory example with a security agent; Docker packaging polish.

## Later

Designed but not scheduled; each is built when a concrete need arrives.

- Kubernetes (CloudNativePG, NetworkPolicies, ServiceAccount identity), replicas of one agent, **Sub-runs**, a web capability ([ADR-0017](adr/0017-brokered-egress-credential-broker-no-general-internet.md)), SSO for operators, quorum approvals.
- Public listeners and an ingress gateway ([data-platform.md](design/data-platform.md)); built-in inbound adapters are not planned, because the orchestrator handles Slack, GitHub and email.
- MCP hosting with exclusive host leasing ([trust-and-egress.md §6](design/trust-and-egress.md)).
- Cross-platform provenance for Results ([trust-and-egress.md §4.5](design/trust-and-egress.md)).
- Orchestrator Pattern B (waiting executions, dynamic callback URLs, reattachment).
- Daily-budget machinery: a daily cap, reconciliation, daily scopes, the Memory-upkeep floor ([memory.md](design/memory.md)).
- Archival of Session partitions and Facts ([memory.md](design/memory.md)); private Memory scopes with confidentiality labels.
- Contract migrations and `client_versions` ([operations.md](design/operations.md)).
