# Roadmap

Each milestone ends with something runnable and tested. Terms are defined in [GLOSSARY.md](../GLOSSARY.md). Targets come from [ADR-0015](adr/0015-load-target-team-tier-external-orchestration.md). The design is in the [six specs](architecture.md).

| # | Milestone | Outcome |
|---|---|---|
| 0 | **Repository foundations** ✅ | Layout, tooling, docs, glossary, ADRs, research, adversarial review |
| 0.5 | **Design closure** (in progress) | The exit criteria below hold |
| 1 | **Walking skeleton with n8n** | One agent, end to end through the real contract and the real platform core, without outbox or delivery. See M1 |
| 2 | **Durable work** | Claim epochs and fencing, Incarnations, up to `max_concurrent_runs`, Session locks, crash and restart recovery, the side-effect journal, the outbox and delivery module in the broker with Standard Webhooks signing, private per-slot workspace areas |
| 3 | **Always-on** | Schedules and intake rules (dedup, per-source caps, a bounded queue whose overload is rejected at intake) |
| 4 | **Human-in-the-loop** | Both Human request kinds, Parked runs, operator principals and roles, `ao approve` and `ao answer`, sink decisions, operation-bound Permits at the broker, effect tools including the approvable `git_push`; then the two-agent slice through the real contract (C24) |
| 5 | **Factory slice** | Extensions and skills; a two-agent Software Factory slice (coder and reviewer) run by n8n; Memory Stage A gated on a replay set taken from the slice |
| 6 | **Memory Stage B** | Stage B (semantic search), gated on marginal gain. Stages C and D are [Later](#later) |
| 7 | **Operations hardening** | Zero-pause backup and restore, Recovery mode, the ledger (erasures and security records), erasure with the complete scan, the claim hold and Run cancellation, upgrades, credential rotation, alerts, the `reference` telemetry profile, `ao inspect`, a load test at the ADR-0015 targets |
| 8 | **Objectives, threads, examples** | Objectives with protected `done_when`, keyed-thread **Session strategy**, `ao objective complete`, packaged examples (including a security agent in the factory example) |
| Later | | See [Later](#later) |

## M0.5 exit criteria

M0.5 ships documents, measurements and spikes, not product code. It closes when every item holds; each has an owner artefact in the repository.

1. **Consistency.** The ADRs, `GLOSSARY.md`, `architecture.md`, `technical-decisions.md`, `data-store-requirements.md`, the READMEs and the module docstrings agree with the six specs. Each spec's list of edits for other documents is applied. A search for the retired terms (pgmq, per-agent data service, quarantine, a default daily Budget, `agent_id` row-level security, "no network" without the broker exception, PgBouncer, ingress gateway, signed provenance, lineage IDs, confidentiality labels, fleet Checkpoint, shared provider rate limiter, the Slack Relay, Results by reference (`attested_result`, `accept_results_from`, `declassify`), processing acknowledgement (`require_ack`), pre-call budget reservation, in-database hash chains, area labels and `ao area relabel`, the per-Run Exposure level, `ao import --as`, the HTML Run viewer, `declared_trust`, `part_trust`, question addressees, correlated coalescing (`coalesce: same_correlation`, `max_coalesced`), `base_attempt_id`, `settled_actual`, `volume.delete`, the in-memory storage fake, virtual-clock fair sharing, direct human Channel delivery and the `notification` kind, signed artefact links, scratch retention, `run_reads`, `exposure_marks`, `area_writes`, `dataset_epoch`, the `user` trust level and `trust.gate_below`, operator-review Human requests, a Human-request `subtype`, `memory_read_ids`, the alias trigram index, `on_over_quota`) finds no live use: only history, rejected-alternative notes and [Later](#later).
2. **No hidden pending decision.** No spec contains an unresolved "Depends on pending decision" marker. Every row in a spec's "Open" table names the milestone that closes it or is recorded as accepted.
3. **Capacity model** at the ADR-0015 targets (500 Runs a day, about 20 calls per Run, 4 concurrent Runs, 10 Triggers a second, 20 agents): database connections and per-agent pool allocation, transactions per second, WAL and storage growth, backup size, slot containers and per-slot networks (about 100 for 20 agents), Docker address-pool use, per-agent provider limits, approvals per agent per day, and cost per Run at the assumed model price. Defaults the specs mark as proposals are confirmed or changed.
4. **Sandbox spike** passes the acceptance tests of [execution.md §8](design/execution.md) on Linux and on Docker Desktop for macOS: slot hardening, per-slot private areas, per-slot internal networks, loss of the Harness connection kills tool processes (including the reaper under a full PID cgroup), and the DNS canary (a slot cannot resolve an external name). It includes **Docker Desktop isolated gateway mode**: with `com.docker.network.bridge.gateway_mode_ipv4=isolated` and `internal: true` on Docker Engine 28+, the bridge has no host address and no host service is reachable ([trust-and-egress.md §5.2](design/trust-and-egress.md)); the result decides what the macOS development setup supports.
5. **Broker spike** shows: provider SDKs reach their API through the tunnel listener; git smart-HTTP, npm and pip work through reverse endpoints with a credential the runner never sees; a state-changing request is refused when the effect-trail write fails.
6. **Platform spike** shows: one role per agent cannot reach another database (P3); the transaction-scope lint passes; per-agent pools and `CONNECTION LIMIT` hold under the capacity model's connection counts; the Postgres major version and pgvector version are chosen on their merits, with CloudNativePG support recorded; a new file in the shared secrets directory is picked up without recreating a container (P24); an import into a different platform or under a different agent ID is refused.
7. **Search spike** measures `pg_textsearch` filtered-query latency and deletion behaviour on the replay set, including whether compaction removes deleted terms or erasure must run `REINDEX` ([memory.md MEM-2.6](design/memory.md)). If it fails, Postgres built-in full-text ranking is used behind the same seam ([TD-25](design/technical-decisions.md)).
8. **Orchestrator spike** confirms the unverified details of [orchestration-and-operators.md](design/orchestration-and-operators.md): Standard Webhooks signature verification in n8n, checked by hand here and automated as test C21 in M2. n8n is the only orchestrator tested in v1.
9. **Threat model**, a short document derived from [trust-and-egress.md §0.3](design/trust-and-egress.md), listing adversaries A1 to A6, the trusted computing base and the residual risks.
10. **M1 acceptance** is the scenario list in M1 below; it becomes executable tests before M1 starts.

## M1: walking skeleton with n8n

The smallest slice that touches every boundary of the real design, so later milestones add depth rather than new boundaries.

- **Platform core:** control database, one data service routing by agent credential to a database per agent with its agent, intake, operator and internal listeners (the broker's authorise calls use the internal one), `ao deploy` (roles, database, secrets, migrations, schedule registration; no schedule fires before M3), per-agent credentials with token exchange. The orchestrator (`service`) credential has the fixed `external` ceiling. `ao deploy` creates one bootstrap `admin` principal and its token; the full operator-principal model, roles and `ao approve` arrive in M4.
- **Harness:** the faux provider and one real provider; the agent loop with streamed events; **Sessions** with provenance on every entry; a per-Run **Budget** with each model call charged when it settles and attempt records, including the `attempt_payloads` manifests and price-table loading; secret scrubbing at the model boundary and before storage; `ao-harness health` for readiness.
- **Tool runner:** one tool slot with its supervisor and `read`/`write`/`bash`, scratch, no credentials; the broker with the tunnel plus one git-read path; the policy check by **Effect class**. M1 performs no credentialed effects, so the side-effect journal arrives in M2 ([execution.md](design/execution.md) §0).
- **Orchestrator contract:** n8n submits a Trigger with a correlation ID on the intake listener and reads the Result by `GET /v1/results/{correlation_id}`, fetching artefacts with `GET /v1/artefacts/{id}` under its bearer token and grant; the versioned `ao.result` schema.
- **Operator CLI:** `ao run` and `ao results` act as the bootstrap `admin` principal; `ao run` submits a Trigger ([orchestration-and-operators.md](design/orchestration-and-operators.md) owns it).
- `metadata` telemetry; compose from day one; a CI integration job against a throwaway Postgres.
- **Ownership-scoped interfaces carry `incarnation_id` and `epoch` from the start** (claim, run-scoped writes, the runner protocol), with trivial values (a single incarnation, epoch 1). Intake and authentication calls carry neither. M2 adds depth, not fields.
- **Harness restart:** in M1 every interrupted Run ends `failed(interrupted)` with a Result; there is no recovery claim, probation or repair until M2.

Not in M1: outbox, callback delivery (test C5b is M2), webhook signing, the journal and recovery, the ledger, any rate limiter, operator roles beyond the bootstrap `admin`.

**M1 acceptance scenarios** (each becomes an executable test):

1. n8n submits a correlated Trigger with a `service` credential; the agent clones a repository through the broker's git-read path (against a local git stub whose CA is supplied as the host record's `ca_file`, [trust-and-egress.md §5.10](design/trust-and-egress.md#510-failure-modes)), runs a command in the slot, and n8n reads the Result by `GET` with the typed fields of the declared schema.
2. A replayed Trigger with the same correlation ID returns the same Result and creates no second Run.
3. The Trigger's trust is stamped from the credential's fixed `external` ceiling.
4. A credential for agent A cannot submit to, read from or reach the database of agent B.
5. `ao run` submits a Trigger as the bootstrap `admin` principal and the Result is readable with `ao results`; a `service` token on the operator listener is refused.
6. A slot holds no credential and has no route except the broker: a direct connection and an external DNS lookup both fail; a destination not on the allowlist is refused by the broker; a state-changing git request is refused.
7. A Run stops when spent reaches its per-Run cost cap; each model call is charged when it settles, so overshoot is at most one call.
8. A known secret value in a tool result reaches neither the model nor the stored Session.
9. Every ownership-scoped client request and database write carries `incarnation_id` and `epoch`; a request with a wrong epoch is refused.
10. The Harness opens no inbound port; the faux-provider suite runs without Docker against recorded HTTP fixtures of the data service, and the integration suite runs with Docker against the real service on Postgres.
11. A Harness restart mid-Run ends the Run `failed(interrupted)`; n8n reads that Result by `GET` and does not poll for ever.

Each row of the test list in [orchestration-and-operators.md](design/orchestration-and-operators.md) §14 names its milestone and is split into subcases where parts land later: M1 covers the trust subcases for the fixed ceiling, callback delivery follows in M2, and every other subcase lands with the milestone that introduces its mechanism.

## M2 to M8: scope by milestone

- **M2 Durable work.** The Work item state machine, claim epochs and fencing with real depth behind the M1 fields, Incarnations, Session locks, admission by priority class and arrival order with per-source caps, restart recovery with suspects and solo crash counting, Parked-run storage, the journal and unknown state, the outbox and the delivery module in the broker with Standard Webhooks signing (the callback delivery tests), private per-slot persistent areas, shutdown drain, correlated crash-limit items landing `blocked`.
- **M3 Always-on.** Schedules fired by the data service, intake rules (dedup, per-source caps, a bounded queue whose overload is rejected at intake with 429; nothing accepted is later dropped), `grants.yaml` validation in `ao deploy`.
- **M4 Human-in-the-loop.** `approval` and `question` requests, Parked runs as a full state machine, individual operator principals with the roles `viewer`, `approver` and `admin`, service credentials that cannot approve, `ao approve` and `ao answer` (any `approver` or `admin` answers a question; one cap bounds the open questions per agent), the `human_request.opened` event for the orchestrator (it carries the request ID, the `ao approve <id>` / `ao answer <id>` command and the inspect reference, resolvable with `ao inspect` from M7), the sink decision table with "allow once" and "always allow" updating `egress.yaml`, Permits bound to the exact operation digest, effect tools (including the approvable `git_push` the factory slice needs), tool declarations with definition hashes, the approval-volume metric. The two-agent slice through the real contract (n8n, C24) follows directly.
- **M5 Factory slice.** `setup(agent)` Extensions and skills; the Software Factory slice (coder and reviewer) orchestrated by n8n and a packaged compose; Memory Stage A (Run notes, `remember`/`forget`, keyword search with `pg_textsearch`, `search_sessions`) with its gate evaluated on a replay set taken from the slice, plus the funded real-model eval cap.
- **M6 Memory Stage B.** Stage B (semantic search) is applied to production only after Stage A's gate decision is recorded; a stage that misses its gate ships off and is reported as not delivered. A memory-growth load test follows. Stages C and D are [Later](#later); their schema seams stay.
- **M7 Operations hardening.** Base backups, the WAL archive and blob copy, per-agent export and import (import restores the same agent on the same platform only and replays the whole agent ledger), Recovery mode, the ledger of erasures and security records and its replay, erasure across the platform (subject index, complete scan, the claim hold with Run cancellation, repeated delta passes on every agent, post-hold purge confirmation, area reset on every agent), N and N-1 upgrade tests, rotation and incident procedures, the `reference` profile, `ao inspect` (the audited, read-only inspection API and CLI; there is no HTML viewer), alert rules, and a load test at the ADR-0015 targets that also measures approvals per agent per day.
- **M8 Objectives, threads, examples.** Objectives with JSON checklists, reviews and protected `done_when`; keyed-thread Session strategy; `ao objective complete` for `done_when: human`; `examples/config-only` and `examples/custom-logic`; the packaged factory example with a security agent; Docker packaging polish.

## Later

Designed but not scheduled; each is built when a concrete need arrives.

- Kubernetes (CloudNativePG, NetworkPolicies, ServiceAccount identity), replicas of one agent, **Sub-runs**, a web capability ([ADR-0017](adr/0017-brokered-egress-credential-broker-no-general-internet.md)), SSO for operators, quorum approvals.
- Public listeners and an ingress gateway ([data-platform.md](design/data-platform.md)); built-in inbound adapters are not planned, because the orchestrator handles Slack, GitHub and email.
- MCP hosting with exclusive host leasing ([trust-and-egress.md §6](design/trust-and-egress.md)).
- Cross-platform provenance for Results ([trust-and-egress.md §4.5](design/trust-and-egress.md)).
- Orchestrator Pattern B (waiting executions, dynamic callback URLs, reattachment).
- Daily-budget machinery: a daily cap with pre-call reservation, reconciliation, daily scopes, the Memory-upkeep floor ([memory.md](design/memory.md)).
- Memory Stages C (Entities, graph, time channels) and D (Observations, consolidation, `reflect`) ([memory.md](design/memory.md)).
- Approving from Slack as an additive `via: relay` path; a tested Kestra router (it is documented as a polling router and untested in v1).
- Partitioning and archival of Session tables, and archival of Facts ([memory.md](design/memory.md)); private Memory scopes with confidentiality labels.
- Contract migrations and `client_versions` ([operations.md](design/operations.md)).
- Direct human delivery through Channels as an additive delivery kind; until then people are notified by the orchestrator from the Results and events it receives.
- A web viewer with an approval page, with its own login and CSRF design; v1 inspects with `ao inspect` and approves with `ao approve` and `ao answer`.
- A per-agent document store for Applications (collections under grants, versioned writes) ([data-platform.md](design/data-platform.md) §7).
- The `tablespace-quota` profile (a hard per-agent disk quota through a tablespace); byte-quota monitoring stays in v1.
- Opt-in debug retention of a finished Run's scratch.
