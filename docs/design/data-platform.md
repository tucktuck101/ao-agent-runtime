# Data platform: one service, one Postgres, a database per agent

Design for the **Data layer** of a factory of agents: **one data service that routes by the caller's credential, one PostgreSQL server holding a separate database per agent, a connection allocation, a byte quota and monitoring per agent, and one broker process that holds every effect credential and delivers outbound callbacks.** Backup is zero-pause: a continuous base-backup and WAL archive give point-in-time recovery of the whole cluster, and restoring one agent is a documented logical export and import. The decision is recorded in [ADR-0018](../adr/0018-one-data-platform-per-factory.md) and replaces "a data service per agent" in [ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md). Terms in **bold** are defined in [GLOSSARY.md](../../GLOSSARY.md); new terms are in [§0.3](#03-new-terms).

Nothing here is implemented. Names of tables, endpoints, commands and files are indicative. Numbers marked *proposal* are defaults to be confirmed by the capacity model and the restore drill. External facts were checked against the primary sources in [§9](#9-external-facts-relied-on); anything not checked is tagged **[INFERENCE]** and is a named test in [§8](#8-acceptance-tests-and-verification-plan).

Decisions this document relies on that are taken elsewhere are listed in [§0.2](#02-decisions-taken-elsewhere-that-this-document-relies-on); what is still open is in [§11](#11-open).

## Contents

0. [Scope, premises, capacity](#0-scope-premises-capacity)
1. [Topology](#1-topology)
2. [Resource governance](#2-resource-governance)
3. [Listeners, credentials and intake](#3-listeners-credentials-and-intake)
4. [Identity routed by one service](#4-identity-routed-by-one-service)
5. [Backup and restore](#5-backup-and-restore)
6. [Erasure inside the platform](#6-erasure-inside-the-platform)
7. [Application document store (Later)](#7-application-document-store-later)
8. [Acceptance tests and verification plan](#8-acceptance-tests-and-verification-plan)
9. [External facts relied on](#9-external-facts-relied-on)
10. [Interfaces required from other designs](#10-interfaces-required-from-other-designs)
11. [Open](#11-open)

---

## 0. Scope, premises, capacity

### 0.1 Decisions this document implements

| Decision | Content |
|---|---|
| Topology | One data service routing by credential; one Postgres, a database per agent; allocation, quota and monitoring per agent; no external connection pooler; per-agent restore is a logical export and import |
| Backup | Zero-pause: base backups plus a continuous WAL archive (PITR), continuous blob copy, recovery mode after a restore. Nothing is paused or snapshotted |
| Ledger | Erasure and security records only, outside the databases, so erasures and revocations are re-applied after a restore. Built in M5, with the erasure foundation |
| Operator API | Credentials the agent never holds; `pukumahi deploy` provisions; the compose identity is a per-agent secret exchanged for short-lived tokens; individual operator principals obtain each 15-minute token by sending one signed login assertion made with an Ed25519 key ([§4.2](#42-principals-and-credentials)); service credentials have scoped rights and can never approve |
| Intake | Triggers come only from the orchestrator (through the data service's intake listener) and from `pukumahi run`; Slack, GitHub and email are the orchestrator's business. Trust is stamped from the credential kind |
| Delivery | Outbound deliveries run as a separately scheduled module in the broker process |
| Transport | Identity by token exchange (operators: a signed login assertion). No internal certificate authority on a single-host Compose deployment; TLS on every connection that crosses a host boundary ([§4.7](#47-transport-security)) |
| Erasure | Complete inside the platform, as a reviewed loop: every pass is a complete, read-only scan of every registered agent's database and blobs, held or not; operator review of the hits; a hold only on the agents with confirmed hits (in the hold transaction the confirmed set is revoked, their Runs are cancelled and every slot's area is reset); purge, release, and another pass until a review closes with no confirmed hit, provided every area copy of every agent has been reset through slot tasks, every slot a wait-set Run left has been reset again, and every Run that was non-terminal when those tasks were created has ended. One erasure is active per platform; control-plane personal data of an operator subject is pseudonymised |
| Capacity | Per agent: up to 500 Runs a day, 10k model calls a day, 4 concurrent Runs, bursts of 10 Triggers a second; up to 20 agents per platform |
| Broker | The credential broker and the egress proxy are one component, the **broker** ([trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker)); this document places it ([§1](#1-topology)) |

### 0.2 Decisions taken elsewhere that this document relies on

| Decision | Where it lives | Used here |
|---|---|---|
| Trust is stamped at intake from the credential kind (`external` for a `service` credential, `operator` for an operator token); everything a Run writes is `external`; gating is at sinks | [trust-and-egress.md §1, §2, §4](trust-and-egress.md#1-provenance-model) | §3.4, §4.3 |
| Trust across agents: orchestrator (`service`) credentials stamp `external`; one agent's Result reaches the next as ordinary external content; intake reads no other agent's database | [trust-and-egress.md §4](trust-and-egress.md#4-trust-across-agents), [orchestration-and-operators.md §6](orchestration-and-operators.md#6-trust-across-agents) | §3.4 |
| One broker is the only network route of tool runners, with a tunnel listener for Harnesses | [trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker) | §1.1, §1.3, §3.1 |
| The orchestrator contract (correlation IDs, one Result each, Standard Webhooks, lookup, artefact reads under bearer auth) and the operator principal model | [orchestration-and-operators.md](orchestration-and-operators.md) | §3, §4 |
| Build order: the platform subset of M1, delivery in M2, the ledger in M5, backup and restore in M7 | [roadmap.md](../roadmap.md), [§1.7](#17-build-order) | §1.7 |

### 0.3 New terms

| Term | Meaning |
|---|---|
| **Platform** | The shared Data layer deployment: `data-service`, `broker`, `postgres`, the ledger volume and the backup target. Per-agent Harnesses and tool-runner slots are not part of it. It is owned by a platform operator, not by any agent repository |
| **Control database** | `pukumahi_control`, a database in the same Postgres. Holds the agent registry (with each agent's cursor generation, `agent_key` check value and `restore_pending` flag), agent networks, credentials, principals and their public keys, quotas, heavy-job slots and the slot-volume inventory, and the platform ID, the recorded timeline and the Postgres major (`platform_state`), and the grants tables ([§4.8](#48-the-runtime-half-of-grantsyaml-and-the-grants-tables)). Holds no agent content; its personal data is the principals' display names and contact fields and the governed `source` address in its event tables ([§4.2](#42-principals-and-credentials), [§6.1](#61-reach)) |
| **Agent database** | `agent_<id>`: everything one agent persists (Sessions, Work items, journal, Memory, outbox). No `agent_id` column |
| **Ledger** | The append-only, hash-chained record of erasures and security events, outside the databases, that survives a restore (§5.4) |
| **Recovery mode** | The fail-closed state an agent is in after a restore or import until an operator opens it (§5.6) |
| **Cursor generation** | An opaque random token per agent (128 bits, base32) kept in `pukumahi_control.agents`. A new one is minted when a restore is detected and on every per-agent import ([§5.3](#53-restore-procedure-fleet-to-a-point-in-time), [§5.7](#57-restoring-one-agent-logical-export-and-import)); a Postgres major upgrade moves no data back in time and keeps it ([§5.10](#510-postgres-major-upgrade)). Results and their cursors carry it; a cursor of any other generation is stale (`409 cursor_generation_stale`, [orchestration-and-operators.md §4.6](orchestration-and-operators.md#46-replay-lookup-and-reconciliation)). Restore *detection* is separate and internal: the Postgres timeline, read from `pg_walfile_name(pg_current_wal_lsn())`, is compared with the one in `platform_state` ([§5.6](#56-recovery-mode-fail-closed-per-agent)); no client sees it |
| **Slot task** | A desired-state row in the agent database, beside `slot_areas`, for one tool-runner slot's volumes (`area.reset`, `scratch.wipe`), executed and acknowledged by the Harness ([§1.8](#18-slot-tasks-and-the-volume-inventory)) |

### 0.4 Capacity this design is sized for

Per agent: 500 Runs a day, 10,000 model calls a day, up to 4 concurrent Runs, bursts of 10 Triggers a second. Platform: up to 20 agents. Arithmetic, not measurement; the load test of the roadmap verifies it.

| Quantity | Arithmetic | Result |
|---|---|---|
| Domain transactions per agent | 10,000 calls × about 3 (settle, append, journal) + 500 Runs × about 20 (claim, entries, complete, outbox) + the broker's per-request authorisations, 500 Runs × about 50 requests (reads and effects) with one transaction each **[INFERENCE]**; the capacity model supplies the real count | about 65,000 a day, 0.75/s average |
| Peak transactions per agent | 10 Triggers/s intake + 4 Runs × about 5/s + the broker's authorisations, bounded at 50/s by its rate limit and at 8 in flight ([trust-and-egress.md §5.9](trust-and-egress.md#59-rate-limits-and-quotas)) | about 80/s |
| Peak server-connection time, all 20 agents at once | 20 × 80/s × about 5 ms | about 8 connections busy; 120 are allocated for burst and for slow statements (vector search is bounded at 800 ms, MEM-4.4) |
| Session text | 500 Runs × 50–500 KB (requirements item 2) | 25–250 MB/day/agent |
| Memory | 1–20 Facts per Run × about 6 KB per embedding | 3–60 MB/day/agent |
| `egress_log` rows | one per authorised broker request, read rows included: 25,000 a day × about 400 bytes with indexes | about 10 MB/day/agent |
| Growth per agent | 40–320 MB/day | 15–117 GB a year; 20 agents: 0.3–2.3 TB a year |
| WAL archived | written bytes × a full-page-write factor of 2–3 **[INFERENCE]** | 1–15 GB/day across 20 agents |
| Ledger | erasure and security records only | kilobytes a day |

Defaults derived from this table (all *proposals*): a pool of 6 connections per agent (transactions last a few milliseconds, so six connections carry the peak); per-agent write rate 4 MiB/s; hard quota 100 GiB database plus 50 GiB blobs; a 30-day backup retention. They are configuration; the mechanisms do not depend on the values.

---

## 1. Topology

### 1.1 Components

```mermaid
flowchart LR
    subgraph Outside
        ORCH[Orchestrator: n8n, Kestra]
        OPS[Operators: pukumahi CLI, pukumahi run]
    end

    subgraph Agents[Per-agent compose stacks]
        H1[Harness A] --- R1[Tool-runner slots A]
        H2[Harness B] --- R2[Tool-runner slots B]
    end

    subgraph Platform
        DS[data-service<br/>agent / intake / operator / internal listeners]
        BRK[broker<br/>credential broker, egress proxy, delivery module]
        PG[(postgres<br/>pukumahi_control + agent_A + agent_B ...)]
        LG[(ledger volume)]
        BK[(backup target)]
    end

    ORCH -->|intake listener: Triggers, Results| DS
    OPS -->|operator API| DS
    H1 & H2 -->|agent API, scoped token| DS
    H1 & H2 -->|tunnel listener: providers| BRK
    R1 & R2 -->|per-slot networks| BRK
    BRK -->|authorise, log, delivery claim and outcome, egress config: internal API| DS
    BRK -->|outbound, allowlisted| NET((Internet))
    DS --> PG
    DS --> LG
    PG -->|WAL archive| BK
    DS -.->|blob copy, ledger shipping| BK
```

| Component | Contents | Holds database credentials | Scales |
|---|---|---|---|
| `data-service` | Domain operations, token exchange, blob store, schedules, expiry sweeper, erasure coordinator, backup jobs (base backup, blob copy), ledger writer (M5). Four listeners ([§3.1](#31-credential-kinds-and-listeners)) | Yes: one role per agent database and one for `pukumahi_control` | One replica until blobs are on S3 ([§1.6](#16-the-service-is-stateless-in-this-sense)) |
| `broker` | The credential broker and egress proxy of [trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker): the only network route of tool runners and the holder of every effect credential. It relays the Harness's provider traffic as an opaque end-to-end TLS tunnel and never sees prompts or the provider key. Plus the **delivery module** ([§3.5](#35-delivery-in-the-broker-process)) that sends outbox deliveries and holds callback signing secrets. It authorises, logs and claims deliveries through the internal API | **No** | One process; more later |
| `postgres` | PostgreSQL from a pinned image with the extensions of [operations.md §2.9](operations.md#29-extensions-and-the-postgres-version); `pg_wal` on its own volume; WAL archiving | n/a | One primary; CloudNativePG later |
| Ledger volume (M5) | The ledger segments ([§5.4](#54-the-ledger)) on a volume separate from every database volume | Written by `data-service` | n/a |
| Backup target | Base backups, WAL archive, copied blobs, shipped ledger segments; separate disk or an S3-compatible bucket | n/a | n/a |
| Per agent: Harness and tool-runner slots | In the agent's own compose stack, not part of the platform. The Harness opens no inbound port ([§3.3](#33-the-harness-opens-no-inbound-port)) | No | One Harness per agent |

Compose now, CloudNativePG later: a Deployment per stateless component, a `Cluster` for Postgres, NetworkPolicies for [§1.3](#13-networks-and-who-may-reach-what).

### 1.2 Who owns the platform

The platform is **its own deployable unit**, kept in this repository under `deploy/platform/` until it is split out. A template-derived agent repository (ADR-0002) contains `agent/`, `agent.yaml`, `grants.yaml` and a compose fragment for its Harness and tool-runner slots; it **starts no Postgres and no data service**. Its compose file attaches to the platform's external networks, and `pukumahi deploy` registers the agent with the platform ([§1.4](#14-provisioning-by-pukumahi-deploy)). One platform operator owns the server's upgrades, extensions, backups, quotas and alerts; the ownership table is [§2.7](#27-alerts-and-who-owns-them). A pgvector or major-version upgrade is one event for the platform, announced by `pukumahi deploy --plan` against every registered agent (operations R-G8); the major-version procedure is [§5.10](#510-postgres-major-upgrade).

### 1.3 Networks and who may reach what

| Network | Members | Purpose |
|---|---|---|
| `pukumahi-orchestrator` | `data-service` (intake listener) and the orchestrator, which joins it as an external network | The orchestrator's route to Trigger intake and Result reads. Nothing else of the platform is on it. Published on a host interface only when the orchestrator runs on another host (then TLS, [§4.7](#47-transport-security)) |
| `harness-net-<agent>` | that agent's Harness, `data-service` (agent listener), `broker` (tunnel listener) | Runtime to data layer and, under the default route profile `broker_tunnel`, to its providers through the broker. One per agent and `internal`, so Harnesses share no segment. Harnesses open **no inbound port** ([§3.3](#33-the-harness-opens-no-inbound-port)) |
| `egress-<agent>-<name>` | one tool-runner slot of that agent and the `broker` | The only route of a runner ([trust-and-egress.md §5.2](trust-and-egress.md#52-network-design)). One per slot, `internal` |
| `pukumahi-operator` | `data-service` (operator listener) and operator tooling | Bound to the host loopback or a VPN interface, never published to the world |
| `pukumahi-internal` | `data-service` (internal listener), `broker` | The broker calling the data service. No agent, no orchestrator |
| `pukumahi-data` | `data-service`, `postgres`, the `pukumahi-provision` job, the backup jobs | Database access. No Harness, no broker |
| `pukumahi-egress` | the `broker` only | The broker's route to the Internet. No other container is attached; `data-service` and `postgres` are **never** on it |
| `pukumahi-backup` | the backup jobs, `postgres` (WAL archive), the ledger shipper, the backup target | Backup traffic only |

Invariants: (1) `data-service` has no route to the internet (it never calls a model, TD-17); (2) no port is published by default except the operator listener on loopback; the intake listener is published only for an orchestrator on another host; (3) no component on `pukumahi-orchestrator` except the data service's intake listener can reach `pukumahi-data`, `pukumahi-operator` or `pukumahi-internal`; (4) Harnesses can reach `data-service` and, through the broker's tunnel listener, the providers they are configured for, and nothing in `pukumahi-data` or of another agent; (5) the `broker` is the only container with a route to the Internet, and tool runners and its own delivery module reach the outside only through its allowlist. In Docker Compose, members of one network can connect to each other's open ports; Harness networks are per agent and Harnesses listen on nothing, so there is no lateral path. Kubernetes uses a NetworkPolicy per agent on top ([ADR-0018](../adr/0018-one-data-platform-per-factory.md)).

**Per-agent networks are external and attached at runtime.** `pukumahi deploy` creates every per-agent network (`harness-net-<agent>`, the per-slot `egress-<agent>-<name>` networks) as an external network owned by the platform, with the isolation options of [trust-and-egress.md §5.2](trust-and-egress.md#52-network-design), and connects `data-service` and `broker` to it with `docker network connect` on the running containers. The platform's compose file never lists per-agent networks, so adding, resizing or removing an agent changes neither shared container's configuration and never restarts a shared service; one agent's deploy cannot reset another agent's model streams or tokens. `pukumahi deploy` records each network's name and subnet in `pukumahi_control.agent_networks`; `data-service` binds its agent listener on the address it holds in each registered `harness-net-*` subnet and rescans on registry change (polled every `revocation_poll`, 2 s). The broker does the same for its slot and tunnel listeners. Because a recreated container loses its runtime attachments, every `pukumahi deploy` first reconnects all registered networks (idempotent). That Compose keeps runtime attachments across a restart and does not recreate a container whose configuration is unchanged is **[INFERENCE]**, tested in P24.

**Secrets are a directory, not a list.** `data-service` and `broker` each mount one secrets directory (per-agent role passwords for the first; effect credentials and callback signing secrets for the second) and load new files on the registry rescan, so adding or rotating a secret writes a file and recreates no shared container; the broker's provider streams survive another agent's deploy. The distribution is [operations.md §3.3](operations.md#33-distribution-of-secrets-in-compose); that a running container sees files added to a mounted directory is **[INFERENCE]**, tested in P24.

### 1.4 Provisioning by `pukumahi deploy`

`pukumahi deploy` (operations §8.1) runs the platform steps as a one-shot container `pukumahi-provision` on `pukumahi-data`, holding the bootstrap admin credential `pukumahi_admin` only for the run (a Docker secret mounted into that container alone). The data service never holds `CREATEDB`, `CREATEROLE`, DDL rights or superuser rights (TD-10).

Per agent `A` (idempotent, each step recorded in `pukumahi_control.agents.provision_state`):

1. **Roles.** `agent_A_owner` (DDL; used by the migration job over a direct connection, never by the data service), `agent_A` (runtime role, `LOGIN`, data rights only, no DDL, no `CREATE`), `agent_A_ro` (optional, read-only operator tooling). Passwords are 256-bit random, stored as SCRAM secrets.
2. **Database.** `CREATE DATABASE agent_A OWNER agent_A_owner CONNECTION LIMIT n`; then `REVOKE ALL ON DATABASE agent_A FROM PUBLIC` and `GRANT CONNECT` to `agent_A`, `agent_A_owner` and, if any, `agent_A_ro` only. Extensions are created by `pukumahi_admin`.
3. **Role defaults.** `ALTER ROLE agent_A SET statement_timeout`, `idle_in_transaction_session_timeout`, `lock_timeout`, `search_path`, `temp_file_limit` ([ALTER ROLE](https://www.postgresql.org/docs/18/sql-alterrole.html)).
4. **Migrations.** `pukumahi-data migrate` as `agent_A_owner`, direct connection, one database (operations §2).
5. **Platform meta.** A singleton `platform_meta(agent_id, db_uuid)` in the agent database; the same pair in `pukumahi_control.agents`. Used by the routing assertion ([§4.5](#45-routing-never-crosses-databases-how-it-is-enforced)).
6. **Registry.** A row in `pukumahi_control.agents` (`db_name`, `db_uuid`, `pool_max`, quotas, `grants_version`, `import_db` and `previous_db` (empty except during an import, [§5.7](#57-restoring-one-agent-logical-export-and-import)), the `agent_key` check value ([§4.4](#44-credential-material-in-the-platform-additions-to-operations-37)), `state='active'`).
7. **Networks and volumes.** Creates and attaches the agent's external networks and records them in `pukumahi_control.agent_networks` ([§1.3](#13-networks-and-who-may-reach-what)); records every slot volume in `pukumahi_control.slot_volumes` ([§1.8](#18-slot-tasks-and-the-volume-inventory)).
8. **Credentials, grants and policy.** Issues the runtime credential ([§3.1](#31-credential-kinds-and-listeners)), loads the operator-owned `grants.yaml` into `agent_grants` and `ingress_grants` (versioned, scope keys hashed with `agent_key`, [§4.8](#48-the-runtime-half-of-grantsyaml-and-the-grants-tables)) together with the agent's service principals and their credentials ([§4.2](#42-principals-and-credentials), [orchestration-and-operators.md §8.3](orchestration-and-operators.md#83-grantsyaml)), and loads into the agent database, as one deploy version, the egress config and tool declarations (the agent's egress-config version, [trust-and-egress.md §2.3](trust-and-egress.md#23-the-allowlist-format)) and the price versions, and upserts the callbacks by logical ID with `enabled` set ([orchestration-and-operators.md §4.1, §8.3](orchestration-and-operators.md#41-callbacks)); the terminal transaction that ends a Work item therefore reads its callbacks locally. The egress and price loads move the agent's current-version pointer ([deploy-loaded state](#deploy-loaded-state)). The broker fetches the current egress config and declarations through the internal API ([§3.1](#31-credential-kinds-and-listeners)). The agent's own provider key is delivered to its Harness as a Docker secret ([operations.md §3.7](operations.md)). The runtime cannot write any of them.
9. **Schedules and Objectives.** Upserted by logical ID from `agent.yaml`, with `enabled` set: its schedules and its Objectives ([deploy-loaded state](#deploy-loaded-state)). The only other source of a schedule is the review schedule of an approved Run-proposed Objective, which belongs to that Objective ([memory.md](memory.md)) and is not deploy-loaded; Extensions register tools and hooks, not schedules.
10. **Routing smoke test.** As `agent_A`, connect to `agent_A` (must succeed) and to every other registered database (must fail); abort provisioning on any other result.

<a id="deploy-loaded-state"></a>**Deploy-loaded state.** Some tables are derived from the operator's files, not from the agent's work. They are policy, and this is the one list of them: in `pukumahi_control`, the grants tables; in each agent database, the egress config versions with the tool declarations and the price versions (**immutable kinds**), and the schedules, the `agent.yaml` Objectives and the callbacks (**logical rows**), loaded by steps 8 and 9 ([operations.md §1.2](operations.md)).

*Immutable kinds.* Each row carries its deploy version, and `deploy_current(kind, deploy_version)` names the one current version of each kind (`egress`, `prices`); registration writes it, and so does an administrator's approved *always allow*, which moves only the `egress` pointer to the new version ([trust-and-egress.md §3.9](trust-and-egress.md#39-allow-once-and-always-allow)). Rows of any other version are **history**: they keep their IDs and stay readable because attempts, journal entries and Results refer to them, but nothing acts on them (no destination is allowed, no model call is priced from them), and a kind with no current version is empty.

*Logical rows.* A schedule, an `agent.yaml` Objective and a callback is one row keyed by its logical ID (schedule ID, Objective ID, callback name) with an `enabled` flag, and is acted on (a schedule fires, an Objective is reviewed and worked, a callback is bound and delivered to) only while `enabled`. Registration upserts the definition from the operator's file and sets `enabled`; a row the file no longer names is disabled, never deleted, because deliveries and Results refer to it. Runtime state lives on the same row and is never reset by registration, restore or import: a schedule's suspension, no-progress count and last fire; an Objective's status and checklist; a callback's paused state and its pending deliveries, which resume when the callback is enabled again. Objectives that a Run proposed and an operator approved are not deploy-loaded and have no `enabled` flag of this kind.

*After a restore or import.* A restored copy of policy is never current. An import restores these tables as rows with their IDs preserved, omits the data of `deploy_current` and clears `enabled` on every logical row; a fleet restore and restore detection delete the `deploy_current` rows of every agent and clear `enabled` the same way. Completing steps 8 and 9 for an agent writes the pointers, sets `enabled` on every row of the operator's files and sets `pukumahi_control.agents.policy_applied_at`; a fleet restore clears `policy_applied_at` for every agent and a per-agent import clears it and then re-runs steps 8 and 9 ([§5.3](#53-restore-procedure-fleet-to-a-point-in-time), [§5.7](#57-restoring-one-agent-logical-export-and-import)); `pukumahi recovery open` needs it set ([§5.6](#56-recovery-mode-fail-closed-per-agent)). An agent's `state` is `active`, `importing` ([§5.7](#57-restoring-one-agent-logical-export-and-import)) or `retired`.

**Retiring an agent** (`pukumahi agent retire`): revoke its credentials, set `state='retired'` (no claims, no intake), cancel every non-terminal Work item (an item with a Run cancels the Run and deletes its scratch and stash; an item that has a correlation ID gets its `cancelled` Result like any cancelled item), take a final export bundle ([§5.7](#57-restoring-one-agent-logical-export-and-import)), stop the agent's stack, delete every volume of its slot inventory directly ([§1.8](#18-slot-tasks-and-the-volume-inventory)), detach and remove its networks, and drop the database only after the bundle's retention (30 days) unless an operator forces it. Retirement writes S-records to the ledger and counts as an erasure source for the agent's data ([§6](#6-erasure-inside-the-platform)); because it ends every item, it never leaves an erasure waiting on a Run of a retired agent.

### 1.5 Connection pools and transaction scope

There is no external pooler. The data service holds one bounded psycopg pool per agent database (`max_size` = the agent's allocation, [§2.1](#21-connection-allocation)) and one small pool for `pukumahi_control`; a request that cannot get a connection within `pool_timeout` (5 s) is answered `503 db_busy` with `Retry-After` and counted. Per-role `CONNECTION LIMIT` is the backstop.

Service code is nevertheless written so that a pooler could be added later by configuration. A lint (CI, no test) rejects session-scoped constructs:

- settings only with `SET LOCAL` or `set_config(name, value, true)` ([SET](https://www.postgresql.org/docs/18/sql-set.html)); no plain `SET`, `RESET` or `DISCARD`;
- no `LISTEN` and no `NOTIFY`: `GET /v1/work/stream` (TD-6) wakes a waiting claim in process and polls the database every 1 s (jittered, backing off to 5 s when idle); correctness never depended on the wake-up, and a claim is not on the sub-10 ms intake path;
- advisory locks only transaction-level (`pg_advisory_xact_lock`); the migration runner (TD-4) and every backup or export job connect directly; cluster-wide serialisation uses leased slot rows ([§2.5](#25-maintenance-and-heavy-jobs));
- no SQL-level `PREPARE`/`EXECUTE`/`DEALLOCATE`, no `WITH HOLD` cursors, no `LOAD`, no temp tables that keep rows across transactions;
- `search_path` and timeouts are role-level defaults (§1.4 step 3).

### 1.6 The service is stateless, in this sense

"Stateless" means: no durable state lives in the process, so a restart loses nothing and replicas can be added. What stays in memory is a cache: the agent registry, the credential table, per-agent pools and rate-limit counters.

| Requirement before a second `data-service` replica | Where it is met |
|---|---|
| Blobs on S3-compatible storage, one prefix per agent, no local blob volume | "S3-compatible later" (TD-14) |
| Token signing keys shared by all replicas | operations §2.6 |
| Revocation seen by all replicas: each replica polls `agents.revocation_generation` and `agent_credentials` every 2 s (`revocation_poll`); operator, token-exchange and erasure operations read the database directly | §4.3 |
| Schedules, expiry sweeps, maintenance and erasure jobs claimed with `SKIP LOCKED` on leased rows, unique `(schedule_id, fire_time)`; no leader election | Already the design |
| Rate-limit counters: per replica, so the effective limit is `replicas ×` the setting. Divide the configured limit by the replica count, or move counters to the database | §2.2 |
| Ledger writer: one writer per segment, so either one replica owns the ledger or segments are per replica with a merged sequence | **Open** ([§11](#11-open)); until resolved the service runs with `replicas: 1` |

Until the last row is resolved, the supported shape is one replica.

### 1.7 Build order

| Milestone | Platform content |
|---|---|
| M1 | The platform subset the walking skeleton needs: the control database, one data service on Postgres (agent, intake, operator and internal listeners), `pukumahi deploy` provisioning one agent database and its credentials, the broker's Harness tunnel plus one git-read path, and a Postgres pool bounded by the agent's allocation. The orchestrator submits a Trigger through the intake listener and reads the Result by `GET /v1/results/{correlation_id}`; `pukumahi run` submits as an operator principal. **Not in M1:** outbox, delivery, webhook signing, ledger, backup, limiter. Every ownership-scoped interface carries `incarnation_id` and `epoch` from M1 with trivial values (a single incarnation, epoch 1); intake and authentication calls carry neither; later milestones add depth, not fields |
| M2 | The outbox and the delivery module in the broker process, with Standard Webhooks signing ([§3.5](#35-delivery-in-the-broker-process)) |
| M5 | The ledger (E- and S-records, [§5.4](#54-the-ledger)) with the erasure foundation of [§6](#6-erasure-inside-the-platform): the reviewed loop, hold, area reset and the full scan |
| M7 | Backup and restore, recovery mode, per-agent export and import, ledger replay, operational hardening of erasure (alerts, drills, capacity) and the load test |

[roadmap.md](../roadmap.md) owns the milestone scenarios; the rest of this document is built as it places it.

### 1.8 Slot tasks and the volume inventory

Workspace volumes belong to the Harness's tool-runner slots ([execution.md §2](execution.md#2-workspace-persistent-areas-and-scratch)); the data service has no route to them and never touches Docker. What it needs done to them after an erasure, a restore or an import it records as **slot tasks**, desired-state rows in the **agent database** beside `slot_areas` ([execution.md §2.2](execution.md)): `slot_tasks(task_id, slot, kind, area NULL, reason, state, created_at, acked_at)`:

| Kind | Meaning | Executed by |
|---|---|---|
| `area.reset` | One area copy, or every area of the slot when `area` is null, is reset and re-cloned at next use | The agent's Harness, through the slot's supervisor |
| `scratch.wipe` | The slot's scratch is deleted | The agent's Harness, through the slot's supervisor |

An open task for the same `(slot, kind, area)` is not duplicated (a partial unique index). The Harness reads its agent's open tasks (`GET /v1/slot-tasks`, served in recovery mode too), executes each on any slot that is not `Bound`, and acknowledges it (`POST /v1/slot-tasks/{id}/ack`). **Two things are single agent-database transactions:** the acknowledgement, the slot's new identity in `slot_areas` and the task's `acked_at`, so a crash cannot leave a task done and the old identity recorded; and a hold's cancel of a Run together with the `scratch.wipe` task for the slot it held and an `area.reset` task for every slot of the held agent, so a lost task cannot leave live scratch or a written area behind. A slot that a wait-set Run unbinds from or ends on gets an `area.reset` task in that Run's unbind or terminal transaction ([§6.2](#62-protocol) step 6). Tasks are created by the coordinator under one `AgentTx` per agent ([§4.5](#45-routing-never-crosses-databases-how-it-is-enforced)); a platform-wide view of open tasks is a fan-out over the agent databases, as `pukumahi inbox` is. Restore and import first revoke the old bindings and clear `slot_id` on the items they block, so those slots are never `Bound` and their tasks do not wait for the blocked items to end; unblocking a `restore_review` item starts a fresh scratch. A slot with an open task is bound to no Run until it is acknowledged ([execution.md §1.5](execution.md#15-slot-state-machine-and-workspace-binding)). A task is done only on acknowledgement; nothing infers completion.

`pukumahi deploy` records every slot volume it creates in `pukumahi_control.slot_volumes(agent_id, slot, volume, kind)`; this inventory is the only slot data that stays in `pukumahi_control`. A deploy that removes a slot or an area, and `pukumahi agent retire`, delete the volumes they orphan **directly** (the `pukumahi` command has Docker access; the Harness has none) and then their inventory rows; the deploy also closes the open slot tasks of the slot or area it removed, so no task is left that no Harness can acknowledge. Restore ([§5.3](#53-restore-procedure-fleet-to-a-point-in-time)) and erasure ([§6.2](#62-protocol)) report an agent `done` only when every task they created is acknowledged and every volume still in the inventory is accounted for: an area volume by an `area.reset` task, a scratch volume by a `scratch.wipe` task (a restore creates one for every slot, an erasure hold for the slots of the Runs it cancels) or by the end of its Run, or the volume is deleted if no slot uses it any more. An orphaned volume whose deletion failed keeps its inventory row and the agent `pending`, so a volume left behind by a reduced `max_concurrent_runs`, a removed area or a retired agent cannot hide erased content.

---

## 2. Resource governance

Separate databases separate access, not CPU, I/O, WAL, connection slots or disk. This section keeps cluster-wide governance (operations R-G1 to R-G6, R-G8, R-G9).

### 2.1 Connection allocation

Server connections, with the proposals of [§0.4](#04-capacity-this-design-is-sized-for):

| Consumer | Allocation | Count for 20 agents |
|---|---|---|
| Agent pools | `pool_max 6` per agent (4 concurrent Runs plus intake or maintenance, plus one for a slow statement) | 120 |
| Control database pool | 4 | 4 |
| Direct connections | migrations 1, `pg_dump -j 4` export 5, backup and base-backup streams 2, monitoring 2, operator tools 5, provisioning 1 | 16 |
| `superuser_reserved_connections` | 3 | 3 |
| `reserved_connections` | 5, for roles with `pg_use_reserved_connections` (the monitoring and operator roles) | 5 |
| **`max_connections`** | the sum, rounded up | **160** (default is 100, [connection settings](https://www.postgresql.org/docs/18/runtime-config-connection.html)) |

Two layers enforce a per-agent limit, each independently:

1. **Client side:** the agent's `AgentContext` owns a psycopg pool with `max_size = pool_max` and an in-flight semaphore (`agent_inflight_max`, proposal 24). A request over the semaphore gets `429 agent_busy`; a request that waits longer than `pool_timeout` gets `503 db_busy`.
2. **PostgreSQL:** `CONNECTION LIMIT` on the role and the database (pool + the direct slots that role may use). It is **only approximately enforced** and is not applied to superusers or background workers ([CREATE DATABASE](https://www.postgresql.org/docs/18/sql-createdatabase.html)); it is a backstop, not the allocation.

`pukumahi deploy --plan` computes the table above from the registry, prints it, and **refuses** to register an agent whose allocation would push the sum over `max_connections` minus the reserved slots. Admission of agent number 21 is therefore a visible decision (raise `max_connections` and memory, or shrink pools), not a runtime surprise. Each connection costs memory in the server; `work_mem` is set per role so that `max_connections × work_mem × a small factor` stays below the memory limit ([resource settings](https://www.postgresql.org/docs/18/runtime-config-resource.html) explain that concurrent operations multiply it).

### 2.2 Aggregate admission

| Limit | Scope | Value (*proposal*) | Over the limit |
|---|---|---|---|
| In-flight requests | per agent | 24 (the broker's authorisation and completion calls are limited to 8 of them, [trust-and-egress.md §5.9](trust-and-egress.md#59-rate-limits-and-quotas), so tool traffic cannot take the cap from the Harness and intake) | `429 agent_busy`; an authorisation refused this way is answered `503 retry_later` before anything is forwarded (a completion after forwarding is retried by the broker, never answered `retry_later`) |
| In-flight requests, intake listener | platform | 32 | `503 platform_busy`, `Retry-After`; keeps a flood on intake from starving the agent listener |
| In-flight database-bound requests | platform | 96 | `503 platform_busy`, `Retry-After` |
| Trigger intake | per agent | bursts of 10/s (a token bucket of 10 per principal, refilled at 2/s, in front of the agent-wide queue cap, [orchestration-and-operators.md §2.6](orchestration-and-operators.md#26-backpressure-and-limits)); per source 50% of `Q_cap` (execution §4.4) | `429` at intake; an accepted Trigger is never dropped later |
| Write bytes | per agent | 4 MiB/s, burst 16 MiB; platform 32 MiB/s | `503 write_rate`, `Retry-After`; bounds WAL generation per agent |
| Upload bytes | per agent | counted in the write rate and the blob quota | `413`/`503` |
| Heavy jobs | platform | [§2.5](#25-maintenance-and-heavy-jobs) | job waits for a slot |
| Control-plane calls (operator API) | platform | exempt from the admission cutoffs of §2.3 | Served last to be shed |

A noisy agent exhausts its own allocation first. Counters are per replica ([§1.6](#16-the-service-is-stateless-in-this-sense)).

### 2.3 WAL and disk headroom

If the file system holding `pg_wal` fills, PostgreSQL panics and shuts down: no committed transaction is lost, but every agent is offline until space is freed. WAL accumulates while archiving fails ([continuous archiving](https://www.postgresql.org/docs/18/continuous-archiving.html)). Therefore:

| Control | Design |
|---|---|
| Layout | `pg_wal` on its own volume (symlink or CNPG `walStorage`, [storage](https://cloudnative-pg.io/docs/1.31/storage/)), separate from the data volume, the ledger volume and the backup target |
| Settings | `archive_mode = on`, `archive_timeout = 60s` ([bounded data loss](https://www.postgresql.org/docs/18/runtime-config-wal.html#GUC-ARCHIVE-TIMEOUT)), `max_wal_size` raised above the default 1 GB to about 8 GB, `max_slot_wal_keep_size` set (default `-1` means a replication slot may retain unlimited WAL, [replication settings](https://www.postgresql.org/docs/18/runtime-config-replication.html)) |
| Measurements | `pukumahi_pg_wal_bytes` (`pg_ls_waldir()`), `pukumahi_pg_wal_free_ratio`, `pg_stat_archiver` (`failed_count`, `last_failed_time`, last archived age), replication slot `wal_status`, `pukumahi_pg_data_free_ratio`, runway = free bytes ÷ 10-minute WAL rate |
| Admission cutoffs on the *free ratio of `pg_wal`, the data volume and the backup target*, whichever is lowest | **Stage 1 (below 25%)**: reject ingest-heavy writes (`503 platform_degraded`): Trigger intake, blob uploads, Memory backfill, index builds, exports. **Stage 2 (below 15%)**: also stop claiming new Runs; running Runs finish or park. **Stage 3 (below 8%)**: control operations only (operator API, backup jobs) |
| Archive outage | Stage cutoffs act on free space, not on rates. Under sustained *maximal* load across 20 agents the runway is minutes; under the sized load (1–15 GB/day) it is days. The alert is on the runway, so the operator sees "archive failing, 36 h of runway" long before stage 1 |

### 2.4 Byte quotas: what Postgres can and cannot enforce

**What PostgreSQL can enforce.** Nothing per database or per role. The `CREATE DATABASE` and `CREATE TABLESPACE` synopses contain no size option ([CREATE DATABASE](https://www.postgresql.org/docs/18/sql-createdatabase.html), [CREATE TABLESPACE](https://www.postgresql.org/docs/18/sql-createtablespace.html)); `temp_file_limit` bounds temporary files per process ([resource settings](https://www.postgresql.org/docs/18/runtime-config-resource.html)). A tablespace is a directory, and capacity belongs to the file system under it.

**Decision.** The data service measures and enforces the quota (`service-quota`). A hard filesystem limit does not exist on the Docker `local` volume driver (execution §2.6 says the same of workspaces); this is stated, not claimed as hard. A physical limit per agent through a tablespace on a bounded file system is Later ([§11](#11-open)).

**The service quota.** Per agent, in `pukumahi_control.agents`: `db_bytes_hard` (100 GiB), `blob_bytes_hard` (50 GiB), soft at 80%.

| Measurement | How, every `quota_interval` (60 s) |
|---|---|
| Database bytes | `pg_database_size('agent_A')` (needs `CONNECT` or `pg_read_all_stats`, [size functions](https://www.postgresql.org/docs/18/functions-admin.html)); a per-table breakdown (`pg_total_relation_size` on the largest relations) every 15 minutes |
| Blob bytes | Counters kept by the blob store, per agent prefix |
| Workspace bytes | Reported by the runner's supervisor (soft quota, execution §2.6); not a Postgres quantity |

| State | Behaviour |
|---|---|
| `ok` | None |
| `warn` (above soft) | Alert `pukumahi_quota_state{agent}` = 1 and a `/status` line |
| `hard` (above hard) | Rejected with `507 quota_exceeded` or `503`: new Trigger intake, new Run claims, blob uploads, Memory writes that grow. **Allowed** for `quota_grace` (10% above hard): the in-flight Runs' own writes (entries, journal, settlement) so they can finish or park. Beyond grace the Run stops with reason `quota_exhausted` and becomes `resumable`; nothing is lost |
| Recovery | An operator frees space (`pukumahi delete`, raise quota) and the state returns to `ok` at the next measurement |

**Overshoot is bounded.** The most an agent can write between two measurements is `write_rate × (quota_interval + admission delay)` = 4 MiB/s × 65 s ≈ 260 MiB. Admission therefore requires `Σ hard quotas × 1.0 + 20 agents × 260 MiB ≤ 0.7 × data volume`; `pukumahi deploy --plan` prints it and refuses otherwise unless `quota.oversubscribe: true`, which turns the free-space alerts of §2.3 into the real protection. For 20 agents at 150 GiB that is a data volume of about 4.3 TB. Bloat from dead tuples counts in `pg_database_size`, so the quota sees it; autovacuum is cluster-wide and not tunable per database (see §2.5).

### 2.5 Maintenance and heavy jobs

Postgres has no per-database CPU or I/O budget. The platform schedules the heavy work itself.

**Slot table.** `pukumahi_control.heavy_slots(kind, capacity)` and `heavy_leases(kind, agent_id, owner_incarnation, taken_at)`. A job takes a lease with `SKIP LOCKED`; a lease belongs to an incarnation and is released on completion or when the owning service restarts. (Advisory locks are not used for this, [§1.5](#15-connection-pools-and-transaction-scope).)

| Kind | Capacity (*proposal*) | Jobs (Memory MEM-11.4 and others) |
|---|---|---|
| `index_build` | 1 | HNSW and other `CREATE INDEX CONCURRENTLY`, `REINDEX` of an index rebuild |
| `migration` | 1 | `pukumahi-data migrate` |
| `rebuild` | 2 | Embedding backfill, search-corpus rebuild, `memory rebuild` |
| `purge` | 2 | Deletion purge, blob GC, and the `VACUUM` and BM25 `REINDEX` that follow an erasure purge (MEM-2.4) |
| `scan` | 2 | The erasure scan of each pass: subject index, complete scan including the contents of stash blobs (MEM-9.4) |
| `export_import` | 1 | Logical export, import, `pg_restore` post-data |
| `backup` | 1 | Base backup ([§5.2](#52-backup-base-backups-wal-archive-and-blob-copy)); blob copy runs continuously outside the slots |

- **Windows.** Each kind may have a UTC window (`maintenance_windows`); `index_build` and `export_import` default to the platform's quiet hours; `purge` and `scan` are exempt from every window, so an erasure is never held back by quiet hours.
- **Memory.** `maintenance_work_mem` is set with `SET LOCAL` inside the build transaction by the leasing job, within a platform budget `maint_mem_budget` shared by the leases ([maintenance_work_mem](https://www.postgresql.org/docs/18/runtime-config-resource.html)).
- **Parallelism.** `max_parallel_maintenance_workers` and `max_parallel_workers_per_gather` are set per role (`ALTER ROLE … SET`); `autovacuum_max_workers` is cluster-wide and not per database, so a vacuum backlog in one agent is visible (`pg_stat_progress_vacuum`, dead-tuple ratio per agent) and alerted, not isolated.
- **Statement discipline.** `statement_timeout`, `lock_timeout` and `idle_in_transaction_session_timeout` are role defaults; maintenance statements override them with `SET LOCAL`. No transaction time limit is set. Migrations, index builds, export and the backup jobs run as the owner or admin roles over direct connections and write no scan-class content.

### 2.6 Why one agent cannot take the others down (and what remains)

| Shared resource | Per-agent control | Remaining shared risk |
|---|---|---|
| Connections | §2.1, two layers | A burst across all agents at once: bounded by the sum |
| Disk (data) | §2.4 quotas, headroom | Autovacuum bloat between measurements; bounded by the overshoot formula |
| `pg_wal` | Write-rate limits, §2.3 cutoffs, runway alert | Sustained maximal load plus an archive outage: minutes of runway. This is a platform-level alert, not an agent limit |
| CPU and I/O | Statement timeouts, parallel-worker limits, heavy slots | Postgres cannot throttle per database; a pathological query is bounded by its timeout |
| Memory | `work_mem` per role, `maint_mem_budget` | The sum of connections |
| Extension and major upgrades | `pukumahi deploy --plan` checks every agent first (R-G8) | One upgrade event for all agents |
| `pg_notify` queue | Not used ([§1.5](#15-connection-pools-and-transaction-scope)) | None |

### 2.7 Alerts and who owns them

The platform operator owns every row. Rules go in the alert-rule file `pukumahi deploy` renders (operations §6.4); thresholds are *proposals*.

| Alert | Condition | Severity |
|---|---|---|
| `pukumahi_archive_failing` | `pg_stat_archiver.failed_count` rising, or last archive older than 5 minutes | critical |
| `pukumahi_wal_runway_low` | runway < 24 h (warning), < 6 h (critical) | warning/critical |
| `pukumahi_pg_free_ratio_low` | any of the three volumes < 25% / 15% / 8% | warning/critical/page |
| `pukumahi_connections_near_limit` | `pg_stat_activity` count > 85% of `max_connections` | warning |
| `pukumahi_agent_pool_saturated{agent}` | pool wait time > 1 s over 5 minutes | warning |
| `pukumahi_quota_state{agent}` | 1 (warn), 2 (hard) | warning/critical |
| `pukumahi_heavy_slot_wait{kind}` | wait > 30 minutes | warning |
| `pukumahi_base_backup_stale` | no successful base backup for 2 × cadence | critical |
| `pukumahi_blob_copy_lag` | oldest uncopied blob > 5 minutes | warning |
| `pukumahi_ledger_ship_lag` | oldest unshipped ledger segment > 5 minutes | critical |
| `pukumahi_routing_violation` | any increment | **page** |
| `pukumahi_agent_key_mismatch{agent}` | an agent answering `503 agent_key_mismatch` ([§4.4](#44-credential-material-in-the-platform-additions-to-operations-37)) | critical |
| `pukumahi_recovery_mode{agent}` | an agent in recovery mode longer than 24 h | warning |
| `pukumahi_erasure_hold_age{agent}` | an erasure hold on an agent older than 15 minutes | warning |
| `pukumahi_vacuum_backlog{agent}` | dead-tuple ratio > 30% for 24 h | warning |

---

## 3. Listeners, credentials and intake

The service holding database credentials and the operator API is not a public surface. Triggers reach it only from the orchestrator and from `pukumahi run`; the Harness needs no inbound path; the outbox has a named deliverer.

### 3.1 Credential kinds and listeners

`data-service` exposes four listeners from one image, each on its own port, network and token audience. A token for one audience is rejected by the others, and a credential of a kind a listener does not accept is refused with 401 before routing. This table is the single definition of credential kinds and listeners; other documents link here.

| Kind | Held by | Bound to | Listener (network; audience) | Rights (closed list) | Can never | Trust stamped at intake |
|---|---|---|---|---|---|---|
| `runtime` | One Harness | one agent | **agent API** (`harness-net-<agent>`; `pukumahi-data`) | The runtime API: every domain operation of TD-5, incarnation registration, token exchange | Call the intake or operator listener; read another agent | n/a |
| `operator` token | One named person, who obtained it by sending one signed login assertion made with a registered key ([§4.2](#42-principals-and-credentials)); 15 minutes, no stored row | a principal; roles per agent ([§4.2](#42-principals-and-credentials)) | **operator API** (`pukumahi-operator`; `pukumahi-operator`) | The operator API as the principal's roles allow, including `pukumahi run` (role `admin` only) | Act beyond the principal's roles | `operator` |
| `service` | The orchestrator, a monitoring system or a script | exactly one agent (the target of its Triggers; a Trigger has no agent field), through a **service principal** that owns the credential ([§4.2](#42-principals-and-credentials)) | **intake listener** (`pukumahi-orchestrator`; `pukumahi-intake`) | `trigger.submit`, `blobs.upload`, `work.cancel_own`, `results.read:own` (work submitted by the same principal) or `results.read:agent`, `artefacts.read` | Approve, answer, read audit, register a callback, erase, restore, open recovery, change egress config. Enforced at issuance (the registry refuses) and per request | `external`, fixed; never `operator` |
| `internal` | The `broker` | the platform | **internal API** (`pukumahi-internal`; `pukumahi-internal`, role `broker`) | The broker's authorise, log and binding calls ([trust-and-egress.md §5.6](trust-and-egress.md#56-request-lifecycle)), the fetch of tool declarations and egress config, and the delivery claim and outcome report ([§3.5](#35-delivery-in-the-broker-process)) | Be issued to a person, a Harness or an orchestrator | n/a |

Route sets:

- **agent API:** `/v1/auth`, `/v1/work`, `/v1/runs`, `/v1/journal`, `/v1/memory`, `/v1/blobs`, `/v1/slot-tasks` (runtime grants).
- **intake listener:** `/v1/triggers`, `/v1/blobs` (attachments only), `/v1/results`, `/v1/work/{cid}/cancel`, `/v1/artefacts`, `/v1/result-schema`.
- **operator API:** `/v1/operator/**`, including the operator forms of Trigger submit and Result reads (`pukumahi run`, `pukumahi results`): approve, answer, delete, erase, unblock, retry, backup, restore, export, import, recovery open, quotas, credentials, egress config (an always-allow answer is an `admin` call of this API). Two routes take no token: `POST /v1/operator/login`, which authenticates by the signature of a registered key over a login assertion, and `GET /v1/operator/platform`, which returns the platform ID and listener name for the CLI's first-use pinning and nothing else ([§4.2](#42-principals-and-credentials)).
- **internal API:** the broker's authorise, log and binding calls, `GET /v1/egress-config` (the current tool declarations and egress config for the broker's slots and destinations; refetched on the registry rescan), `POST /v1/deliveries/claim` and `POST /v1/deliveries/{id}/outcome`.

The agent API and operator API run in one process because both need database credentials; they are separated by listener, network, audience and authority checks, and are separable by flag (`--listen`) should a hardware boundary be wanted. [orchestration-and-operators.md §1.3](orchestration-and-operators.md#13-listeners-per-audience) links here.

### 3.2 The intake listener

The orchestrator calls the data service's intake listener on `pukumahi-orchestrator`. Nothing is published to the world: the orchestrator is a known caller holding a `service` credential, and Slack, GitHub and email are the orchestrator's business. Public listeners and an ingress gateway are Later ([§11](#11-open)). In the data service the intake listener:

1. **Authenticates the caller** with its credential (a hashed bearer secret exchanged for a token, [§4.3](#43-tokens-binding-and-revocation)) and resolves the credential's one agent, which is the Trigger's target.
2. **Applies cheap limits before domain code:** body size (`max_trigger_bytes`, proposal 256 KiB), per-principal rate, content type, JSON depth, and the listener's own in-flight cap ([§2.2](#22-aggregate-admission)).
3. **Stamps trust** from the authenticated credential, never from the request ([§3.4](#34-trust-stamping-at-intake)).
4. **Serves** read endpoints for orchestrators: terminal Results (`GET /v1/results/{correlation_id}`, [orchestration-and-operators.md §4.6](orchestration-and-operators.md#46-replay-lookup-and-reconciliation)) and artefacts (`GET /v1/artefacts/{id}` under the caller's bearer token and grant, [§6.3](#63-governed-references)).

A compromised orchestrator can submit Triggers (stamped `external`), read its own agent's Results and cancel its own Work; it cannot approve, reach the operator or agent API, or raise a trust stamp. It never sees an agent's runtime credential or an operator token.

### 3.3 The Harness opens no inbound port

Every inbound path is on the data service, and the Harness opens no inbound port:

- **Inbound** Trigger intake and status arrive at the intake listener (orchestrator) or the operator API (`pukumahi run`, answers).
- **Streamed output and status** come from the data service read API (Session and Run events) under the caller's grants; this is also what `pukumahi inspect` reads.
- **Outbound** deliveries go through the outbox and the broker's delivery module ([§3.5](#35-delivery-in-the-broker-process)).
- **Extensions.** An Extension in the Harness cannot register an inbound path, a delivery format or a delivery path.

### 3.4 Trust stamping at intake

Trust is stamped by the data service from the authenticated credential, never from the request ([trust-and-egress.md §4.3](trust-and-egress.md#43-intake-stamping)):

| Caller | How a Trigger is authenticated | Trust stamped |
|---|---|---|
| **Orchestrator** (`service`) | Its credential on the intake listener | `trust_ingress` is `external`, fixed for the credential kind; nothing in the body changes it. Another agent's Result that the orchestrator passes on is ordinary external content in the Trigger; intake opens only the target agent's database ([trust-and-egress.md §4.3](trust-and-egress.md#43-intake-stamping)) |
| **Operator** (`pukumahi run`) | An operator token on the operator API | `operator` |

The Harness submits no Trigger and supplies no trust value ([trust-and-egress.md §4.3](trust-and-egress.md#43-intake-stamping)).

**Envelope.** Every Trigger carries the immutable ingress envelope of [orchestration-and-operators.md §2.3](orchestration-and-operators.md#23-trust-stamping) and memory.md MEM-7.1: the authenticating principal (and the issuing credential, for audit), source, correlation ID and receive time. The data service records it on the Work item.

### 3.5 Delivery in the broker process

Outbound delivery (Results and events) is a **delivery module inside the broker process** (M2). It is scheduled separately from proxying: its own task queue with a concurrency cap (*proposal* 8 platform-wide, 2 per receiver) and its own timeouts, so a slow receiver cannot occupy tool traffic. The platform sends nothing to people directly: people are notified by the orchestrator from the Result and event deliveries it receives.

- It claims rows of the `deliveries` transport table (one table, kinds `result` and `event`; [orchestration-and-operators.md §3.5](orchestration-and-operators.md#35-data-model-and-the-terminal-transaction)) through the internal API (`POST /v1/deliveries/claim`, a leased claim with `SKIP LOCKED`), sends, and reports the outcome (`POST /v1/deliveries/{id}/outcome`: complete on a 2xx, otherwise a failed attempt for the retry schedule). **The data service renders each claim at claim time**: a `result` delivery from the stored Result, so redaction and erasure take effect on a replay ([orchestration-and-operators.md §3.5, §3.7](orchestration-and-operators.md#35-data-model-and-the-terminal-transaction)); an `event` delivery from the stored event payload. The claim response is the final request to send, so the module holds no template engine and no database credentials.
- **Signing.** The module holds callback signing secrets (message-authentication keys, not effect credentials) and signs deliveries as Standard Webhooks ([orchestration-and-operators.md §4.3](orchestration-and-operators.md#43-signing-and-verification)); a header credential a receiver requires is a broker record.
- **Destinations.** Callbacks are registered at deploy in `grants.yaml` and loaded per agent into the agent database ([§1.4](#14-provisioning-by-pukumahi-deploy) step 8; [orchestration-and-operators.md §4.1, §8.3](orchestration-and-operators.md#41-callbacks)), each backed by a destination entry in the egress config. Authenticated outbox delivery is not subject to tool sink rules; tool traffic to a callback URL follows the ordinary rules ([trust-and-egress.md §2](trust-and-egress.md#2-sink-gating)).
- Delivery is at least once and complete on a 2xx; receivers send no processing acknowledgement. Every request carries the `delivery_id` and the correlation ID; receivers deduplicate on them (outbox pattern; the receiver must be idempotent). A terminal Result is also retrievable through the intake listener (`GET /v1/results/{correlation_id}`) and by cursor ([orchestration-and-operators.md §4.6](orchestration-and-operators.md#46-replay-lookup-and-reconciliation)), so a lost callback is recoverable.
- A `failed` Result or an event for an expired Human request is delivered even if the Harness is down, because the module reads the outbox, not the Harness.
- The module has no agent API access and no route to `pukumahi-data`; if the broker restarts, unfinished claims lapse and are claimed again.

### 3.6 What the listeners give

| Scenario | Outcome |
|---|---|
| A flood on the intake listener | Limited per principal and by the listener's own in-flight cap; it cannot starve the agent listener |
| A Trigger from the orchestrator | Stamped `external` (the credential kind's trust), never from the Harness or the request |
| A compromised orchestrator credential | Submits `external` Triggers; cannot approve, reach the operator or agent API, or touch a database |
| `failed` Results and expiry events when a Harness dies | Delivered by the broker's delivery module from the outbox |

---

## 4. Identity routed by one service

### 4.1 What routing is

For every request, the database used is a function of the **verified token** and, for operators, an agent named in the path that the token's roles cover. Nothing in a request body, query string or header selects a database.

| Caller | Where the agent comes from |
|---|---|
| Runtime (`agent API`) | `token.agent`, from the verified claims, only. The runtime API has no agent parameter |
| Operator (`operator API`) | The path `/v1/operator/agents/{agent_id}/…`, checked against the operator's role grants (a principal may be limited to named agents). The routes that span agents (the inbox, audit queries, principals) take no agent in the path and return only what the principal's roles allow |
| Intake listener (`service` credential) | The credential's one agent; the Trigger carries no agent field |
| Broker delivery module | The claim returns rows with their `agent_id`; the module reports by `delivery_id`, and the data service resolves the agent from the row |

### 4.2 Principals and credentials

**Individual operator principals** and **service credentials with scoped rights**. The credential kinds, their listeners and rights are the table of [§3.1](#31-credential-kinds-and-listeners). The `runtime`, `service` and `internal` credentials share one table in `pukumahi_control` (the service needs it before it knows which database to open); an operator token has no row. Roles are the three fixed roles of [orchestration-and-operators.md §8.2](orchestration-and-operators.md#82-rights-and-roles): `viewer`, `approver`, `admin`. This document adds the platform rights `platform.backup`, `platform.restore`, `platform.export`, `platform.recovery_open`, `platform.quotas`, `platform.retire`, `credentials.issue` and `data.erase`, which attach to `admin` (assigned for all agents when the action is platform-wide). A `service` credential can never hold an operator or platform right.

```sql
principals(principal_id, kind, display_name, contact, state, agent_id NULL)   -- operator and service principals; principal_id is opaque and is the only way audit names a person; a service principal has exactly one agent_id
principal_keys(key_id, principal_id, public_key bytea, created_at, created_by)   -- an operator's Ed25519 public keys; removing a key deletes its row
principal_roles(principal_id, role, agent_scope text[] NULL)            -- role in (viewer, approver, admin); NULL = all agents
agent_credentials(credential_id, principal_id NULL, agent_id NULL, kind, secret_sha256, state,
                  generation, created_at, activate_at, not_after, revoked_at, revoked_by, reason)   -- kinds runtime, service and internal; each holds the hash of a secret; principal_id is NOT NULL for a service credential and NULL for the others
auth_events(id, at, credential_id, incarnation_id, source, result, token_jti, token_exp)
```

This is the one principal schema; other documents link here.

**A service principal owns its credentials.** A `service` credential row belongs to a service principal bound to one agent, and the principal, not the credential, owns work: correlations, `work.cancel_own` and `results.read:own` are by `principal_id` ([orchestration-and-operators.md §2.5, §3.5](orchestration-and-operators.md#25-correlation-and-dedup)). Rotation ([operations.md §3.6](operations.md)) inserts a new credential row for the same principal, so retries, cancels and Result reads keep working across a rotation and across work parked through it; the issuing credential's ID is recorded with each Trigger for audit only. A service token carries the principal as `sub`. `results.read:agent` is a separate right that a principal must be granted; revoking a principal's credentials does not hand its work to another principal.

A person is recorded by `principal_id` on every approval, answer, erasure, restore and recovery-open (audited). A person approves or answers only with *that person's* operator token (`pukumahi approve`, `pukumahi answer`); a service credential's call is never an approval.

**Operator authentication is by key pair, with no stored session.** `pukumahi keygen` creates an Ed25519 key pair on the operator's machine; an admin registers the public key with the principal (`pukumahi operator add`); the bootstrap admin's key is registered by `pukumahi deploy`. The CLI obtains **every** 15-minute operator token (at `pukumahi login` and each renewal) the same way: it sends one **signed login assertion** to `POST /v1/operator/login`, with no earlier round trip. The assertion is `{pukumahi-login/1, platform_id, listener, key_id, issued_at, nonce}` and an Ed25519 signature over it with the private key. `platform_id` is the ID the CLI has pinned for that server and `listener` names the operator listener. The service accepts it when `platform_id` and `listener` are its own, `issued_at` is within ±60 s of its clock and a registered key `key_id` of an active principal verifies the signature, and then issues the token. It stores nothing and holds no secret for this. Signing the platform ID stops a hostile listener of another platform from obtaining an assertion that is valid on the real one, because the CLI signs only for the ID it pinned for the server it contacts. The CLI pins the platform ID per server. On first use `pukumahi login --server` reads the ID and listener name the listener reports (`GET /v1/operator/platform`, which takes no token and returns nothing else), **prints it and pins it only after the operator confirms it** (or it takes the ID from the operator's configuration), and it **refuses to pin a platform ID that is already pinned to another server**: a hostile server that relays the ID of the platform an operator already uses is refused, and one the operator has never used must be compared against the ID in the operator inventory. The residual risks are stated: an assertion is not single-use (no nonce is remembered), so a captured one buys one 15-minute token within its ±60 s; the operator's clock must be within 60 s of the platform's; a party that can obtain one signature can post-date an assertion by at most the allowed skew; and an operator who confirms a first-use ID without comparing it can be relayed. The operator token carries exactly the claims `sub` (the principal), `aud`, `jti`, `exp` and `kid` (the key it was issued for), and has no credential row. Each request checks the signature, expiry and audience, that the principal is `active`, that the `kid` row is still in `principal_keys`, and reads the principal's roles from `principal_roles`: principal state and `kid` are checked per request, and no re-enable exists ([orchestration-and-operators.md §8.1](orchestration-and-operators.md#81-principals-and-tokens)). **Removing a key** deletes its `principal_keys` row, so no new token is issued under it and every token already minted under it is refused on its next request. **Disabling a principal** sets its state to `disabled` and **reducing a role** changes `principal_roles`; both bite on the next request (within `revocation_poll` on other replicas). Every change to a key, a principal's state or a role writes an S-record first (`key_added`, `key_removed`, `principal_disabled`, `role_granted`, `role_reduced`, keyed by key or principal ID, [§5.4](#54-the-ledger)). Recovery after loss of a key is an admin registering a new one; if no admin key is left, `pukumahi deploy`, which holds `pukumahi_admin`, registers one again for the bootstrap admin. The private key never leaves the operator's machine and the platform stores public keys only, so a leaked database or backup gives no way to sign in. The commands and the sign-in flow are in [orchestration-and-operators.md §8.1](orchestration-and-operators.md#81-principals-and-tokens); single sign-on is Later ([§11](#11-open)).

**Personal data in the control plane** is limited to `display_name` and `contact` in `principals` and one governed address field, `source`, in `auth_events`, `operator_events` and `audit_events` (in an audit actor it is `actor.network.source`). Every other value in those tables is an opaque ID, hash or length, and an audit actor names a person only by `principal_id`. Erasing an operator subject ([§6.1](#61-reach)) pseudonymises `display_name` and `contact` and clears `source` wherever it appears (`pukumahi_control` and the `audit_events` of every agent), keeping `principal_id`, `credential_id` and the public keys (which are not personal data) so audit and revocation stay intact. Audit rows need no other rewriting: they hold no name, contact field or address outside that field. Text that reaches a Session or a model names no person: a denial reads "denied by an operator", and the `principal_id` stays in audit.

### 4.3 Tokens, binding and revocation

| Condition | Design in one service |
|---|---|
| Token bound to its issuing credential or revocation generation, checked per request | The 15-minute token carries `sub` (the principal: an operator or a service principal), `kind`, `agent` (runtime tokens), `cid` (the issuing credential, kept for audit) and `gen` (credential generation; both absent on an operator token, which has no row, [§4.2](#42-principals-and-credentials)), `kid` (operator tokens: the key that signed the sign-in), `rg` (the agent's revocation generation; runtime and service tokens), `inc` (incarnation, runtime only), `jti`, `exp`, `aud`; an operator token carries only `sub`, `aud`, `jti`, `exp` and `kid`. Every request checks the signature, expiry, audience and then the in-memory credential table: state `active` or `retiring` and unchanged `gen` and `rg` (for an operator token, the principal's state and roles and that its `kid` is still in `principal_keys`). The Kubernetes provider later binds the token to the workload identity's generation the same way |
| Immediate revocation | `pukumahi secret revoke` writes the ledger **first** (S-record, once the ledger exists), then the database row, then updates the local table: effective on the next request on that replica, within `revocation_poll` (2 s) on the others ([§1.6](#16-the-service-is-stateless-in-this-sense)). Token exchange, operator calls and erasure always read the row. Removing an operator key takes effect on that key's tokens at once, because operator calls read `principal_keys`; disabling the principal cuts off every key |
| Rotation with overlap, rate limits, audited issuance | operations §3.6 |
| The service mints the incarnation ID, never self-declared | Registration (`POST /v1/incarnations`, execution §3.3) writes it into the next token |
| Tokens carry identity only; grants checked per request | `agent_grants` (versioned) is read through the cache; `grants.yaml` is operator-owned and never reachable from the runtime |
| A blob hash alone does not grant ownership | An ownership row is created only by uploading the full content; the service verifies the hash (TD-6). Blobs are namespaced per agent, so no cross-agent deduplication reveals whether another agent holds a hash |
| Transport | [§4.7](#47-transport-security) |
| Signing keys | One service replica: generated at start, in memory (operations §2.6); with replicas see [§1.6](#16-the-service-is-stateless-in-this-sense) |
| Default grant explicit | The grant materialised at registration (the agent's own Memory scopes) is written into `agent_grants`; an agent's own Sessions, blobs and Work queue are enforced by routing ([§4.5](#45-routing-never-crosses-databases-how-it-is-enforced)), not by a grant |

**What the one service concentrates.** The data service process holds the database passwords of every agent and of the control database. Per-agent roles mean a SQL-injection or a routing bug is contained to one database ([§4.5](#45-routing-never-crosses-databases-how-it-is-enforced)); a **compromise of the process itself** yields every agent's data. This is the cost of one service for all agents and is stated as such: the data service runs with a read-only root file system, no Docker socket, no route to the internet ([§1.3](#13-networks-and-who-may-reach-what)), secrets as files, one non-root uid, and no code from Extensions or plugins.

### 4.4 Credential material in the platform (additions to operations §3.7)

| Secret | Held by | Where |
|---|---|---|
| Per-agent Postgres role passwords (`agent_A`, `agent_A_owner`) | `data-service` (runtime role); `pukumahi-provision` and the migration job (owner role) | Secret files written by `pukumahi deploy` into the secrets directory of `data-service` ([§1.3](#13-networks-and-who-may-reach-what)) and the provisioning and migration jobs |
| `pukumahi_admin` | `pukumahi-provision` only, for the run | Docker secret mounted into that container |
| `pukumahi_ledger_key` (M5) | `data-service`; escrow in the operator inventory | Docker secret |
| Effect credentials, callback signing secrets | `broker` only | Secret files in the broker's secrets directory ([trust-and-egress.md §5.5](trust-and-egress.md#55-credential-store-and-injection)) |
| Per-agent provider key | that agent's Harness only; never the broker or the data service | Docker secret from `pukumahi deploy`; the Harness reaches the provider through the broker tunnel with end-to-end TLS ([operations.md §1.8, §3.7](operations.md)) |
| `agent_key` (one per agent) | `data-service` | A 256-bit random secret file written by `pukumahi deploy` into the data service's secrets directory ([§1.3](#13-networks-and-who-may-reach-what)). It keys the correlation hash, the Trigger fingerprint and the hashes of session and thread-scope keys ([orchestration-and-operators.md §2.5](orchestration-and-operators.md#25-correlation-and-dedup)). Never stored in a database, a bundle or a database backup; it is kept in the operator inventory escrow like `pukumahi_ledger_key`, and a restore or import does not rewind it. A **key-check value**, `HMAC-SHA-256(agent_key, "pukumahi-agent-key-check/1")`, is written with the key by `pukumahi deploy` into `pukumahi_control.agents` and into the registry row of every bundle; it reveals nothing of the key. The service compares it with the loaded key whenever it loads the registry, and an agent whose loaded key does not match answers every listener `503 agent_key_mismatch` and serves nothing; an import refuses a bundle whose check value differs from the loaded key's. A missing, regenerated or mistaken key file therefore stops the agent instead of silently orphaning its hashes. **Not rotated:** stored hashes cannot be re-keyed, so a new key would orphan every correlation, fingerprint and key lookup; its exposure to someone who also holds a database is an offline guess at low-entropy keys such as an email address |

### 4.5 Routing never crosses databases: how it is enforced

Three independent layers; the test plan proves each one alone is enough to stop a misroute ([§8](#8-acceptance-tests-and-verification-plan), P1 to P5).

| Layer | Mechanism |
|---|---|
| **L1: code structure** | The only object that can open a database transaction is `AgentTx`, returned by `AgentRegistry.context_for(agent_id)` and bound to that agent's pool. No function takes a database name, a DSN or a pool. Domain operations receive an `AgentTx`. An import-lint rule forbids `psycopg` outside `pukumahi.data.platform.pools`. The agent id for a runtime request is read once, from the verified token, by middleware |
| **L2: PostgreSQL roles** | `agent_A` has `CONNECT` on `agent_A` only (`PUBLIC` is revoked on every agent database), owns nothing, and cannot read the control database. A pool wired to the wrong database fails to connect |
| **L3: identity assertion in the transaction** | The first statement of every domain operation is the guard of execution §3.4, extended: `SELECT 1 FROM platform_meta WHERE agent_id = $ctx_agent AND db_uuid = $ctx_db_uuid` and `current_database() = $ctx_db`. Any mismatch aborts the transaction, increments `pukumahi_routing_violation` (a page) and disables that agent's pool. The cost is one indexed row in a statement the operation already runs |

Each agent's pool holds only connections of its own role, and settings are transaction-scoped ([§1.5](#15-connection-pools-and-transaction-scope)), so one agent's `SET LOCAL pukumahi.*` values can never be seen by another agent's transaction.

Test (P1 to P5): property tests with randomised interleavings and `pool_max = 1`; forged claims (token for A, path, body and header naming B); a deliberately broken resolver (L1 defeated) must be stopped by L2 and then, with L2 defeated, by L3; a nightly canary writes a marker row through the API for each agent and verifies by direct connection that no marker appears in any other database.

**Cross-agent erasure is not routing.** It reads and writes several agent databases, but only through a coordinator that opens one `AgentTx` per target, one at a time, under an `internal` principal. It never joins across databases.

### 4.6 What replaces the row-level security between agents

With a database per agent, `agent_id` columns, the per-transaction `SET LOCAL pukumahi.agent_id` and row-level security between agents are dropped. **Scopes inside an agent** still need enforcement: they are filters applied by the query and re-checked after retrieval (MEM-4.1), and the Run authorisation envelope is in MEM-7. That is unchanged by this document.

### 4.7 Transport security

Identity is by token exchange (a secret for a 15-minute token) on the agent, intake and internal listeners and by a signed login assertion on the operator listener ([§4.2](#42-principals-and-credentials)); there is no internal certificate authority. On a single-host Compose deployment the platform networks are private Docker networks and traffic on them is not TLS-wrapped. **TLS is required on every connection that crosses a host boundary:** any Kubernetes deployment, a remote Postgres, the backup target over a network, an intake or operator listener published to another host (operator-supplied certificate), and all provider and egress traffic from the broker (public CAs). `pukumahi deploy` refuses a configuration that publishes a listener off-host without a certificate. Volume encryption is unchanged (operations §3).

### 4.8 The runtime half of `grants.yaml` and the grants tables

`grants.yaml` is operator-owned ([orchestration-and-operators.md §8.3](orchestration-and-operators.md#83-grantsyaml)); its reserved key `runtime:` is defined here. Grants are deny-by-default and the schema is closed: `pukumahi deploy` and `pukumahi grants check` refuse an unknown key. An agent's own Sessions, blobs and Work queue are not configurable: no key names them.

```yaml
runtime:
  coder:                              # agent ID; one entry per registered agent
    memory:
      scopes:                         # the most the Harness may ever read or write; a Run's envelope is intersected with it
        - { kind: agent,     read: true, write: true }
        - { kind: thread,    read: true, write: true }
        - { kind: objective, read: true, write: true }
        - { kind: subject, key: acme, read: true, write: false }
    ingress_scopes:                   # operator-owned mapping: which scopes an ingress principal or source adds to a Run's envelope
      - { principal: n8n-coder, source: n8n-factory,
          read:  [{ kind: subject, key: acme }],
          write: [{ kind: subject, key: acme }] }
```

`pukumahi deploy` loads the file into two tables of `pukumahi_control` (versioned; the runtime cannot write them):

```sql
agent_grants(agent_id, version, file_sha256, runtime jsonb, state, loaded_at, loaded_by)     -- state in (active, superseded); one active row per agent
ingress_grants(agent_id, grants_version, principal_id NULL, source_id NULL,
               read_scopes jsonb, write_scopes jsonb)       -- the rows of ingress_scopes, keyed by service principal, not by credential, so a credential rotation keeps its scopes; CHECK (principal_id IS NOT NULL OR source_id IS NOT NULL)
```

At Trigger intake the data service builds the Work item's envelope (memory.md MEM-7.1): the default scopes (the agent scope, the Session's thread scope, the linked Objective's scope) plus the union of the `ingress_grants` rows that match the authenticated principal or the Trigger's source, all intersected with the active `agent_grants.runtime.memory.scopes`; subject scopes enter only through an `ingress_scopes` row. The resolved scopes are stored on the Work item and are immutable; a new grants version applies to Triggers accepted after it becomes active. Validation refuses an `ingress_scopes` entry that names a scope outside `memory.scopes`, a principal or source that does not exist for the agent, or a `write` scope that is not also readable by the Harness.

**Scope keys are never stored in plain form.** The `key` of a `subject` scope in `agent_grants.runtime` and in `ingress_grants.read_scopes` and `write_scopes` is replaced at load by its keyed hash (HMAC-SHA-256 under the agent's `agent_key`, the same hash as `memory_scopes.key`, [§4.4](#44-credential-material-in-the-platform-additions-to-operations-37), MEM-3); intake compares hashes. Both tables are in the erasure inventory ([§6.1](#61-reach)), and a confirmed match purges the superseded versions that hold it.

---

## 5. Backup and restore

Backup never pauses anything. Postgres is backed up by base backups and a continuous WAL archive, blobs are copied continuously, and a restore enters recovery mode that blocks every item that had started (queued items stay queued, and nothing is claimed) until an operator reviews it. This section satisfies operations R-B1 to R-B7.

### 5.1 The units, stated

| Operation | Unit | Mechanism |
|---|---|---|
| **Backup** | The whole cluster, continuously | Base backups plus a WAL archive ([continuous archiving](https://www.postgresql.org/docs/18/continuous-archiving.html)); blobs copied as they are written |
| **Fleet restore** | The whole cluster, to a point in time (default: the end of the archive) | PostgreSQL restores "an entire database cluster, not a subset"; CloudNativePG recovery bootstraps a **new** cluster, never in place ([recovery](https://cloudnative-pg.io/docs/1.31/recovery/)) |
| **Per-agent restore** | One agent | A logical export and import, or extraction from a scratch cluster restored from the fleet backup ([§5.7](#57-restoring-one-agent-logical-export-and-import)) |

Nothing is paused for a backup: no agent, Harness or runner is touched. Workspaces are not backed up: after a restore every area is reset and scratch is wiped by slot tasks ([§1.8](#18-slot-tasks-and-the-volume-inventory)).

### 5.2 Backup: base backups, WAL archive and blob copy

| Item | Design |
|---|---|
| Base backup | Weekly full and daily incremental (`pg_basebackup --incremental` from PostgreSQL 17, [incremental backups](https://www.postgresql.org/docs/18/continuous-archiving.html)); `pg_combinebackup` at restore. The operator must keep the chain: "PostgreSQL has no built-in mechanism to figure out which backups are still needed" |
| WAL archive | `archive_command` to the backup target, `archive_timeout = 60s`; a verifying wrapper that refuses to overwrite and returns success only for an identical pre-existing file (documented requirement) |
| Blob copy | A continuous job in the data service, **outside** the `backup` heavy slot so a long base backup never delays it: it copies each new blob object to the backup target in creation order, polling every `blob_copy_interval` (60 s, *proposal*). Blobs are immutable and content-addressed, so a copy is final. A per-agent high-water mark and `pukumahi_blob_copy_lag` show progress. **A base backup is eligible for restore only once blob copy has caught up to that base backup's start time**: the backup job marks it `restorable` at that moment, and `pukumahi restore` offers only restorable base backups. Objects removed from the live store by GC or erasure stay on the backup target until retention ends (erasure replay re-deletes them after a restore, [§5.9](#59-erasure-and-security-replay)). **Blobs written in the last copy interval before a disaster may be missing; a restore reports them** |
| Workspaces | Not backed up |
| Tool | **Open** ([§11](#11-open)): raw `pg_basebackup` plus a script, or pgBackRest, WAL-G, or Barman Cloud under CloudNativePG (the plugin interface, [backup](https://cloudnative-pg.io/docs/1.31/backup/)). Requirements are fixed here: continuous archive, base backups, restore to a time, verification, retention |
| Retention | 30 days by default (M-5): base backups, WAL, copied blobs. Erased data stays in them until they expire ([§6.5](#65-the-guarantee-and-its-boundary)) |
| Verification | A restore drill every month into scratch (P9); "a backup not restored is not a backup" |
| Placement | A different disk and, in production, a different failure domain from `postgres` and the ledger volume |

### 5.3 Restore procedure (fleet, to a point in time)

`pukumahi restore --to <time>` (role `admin`) runs these steps; no listener serves an agent until step 6 is done for it.

1. **Restore Postgres into a new cluster:** a `restorable` base backup ([§5.2](#52-backup-base-backups-wal-archive-and-blob-copy)), `pg_combinebackup` of the incrementals, WAL replay to `recovery_target_time` (default: the end of the archive). Promotion creates a new timeline ([timelines](https://www.postgresql.org/docs/18/continuous-archiving.html)) with an ID higher than any in the WAL archive; detection reads it from `pg_walfile_name(pg_current_wal_lsn())`, and no checkpoint is forced ([§5.6](#56-recovery-mode-fail-closed-per-agent)). Every restore must go through WAL archive recovery: a volume rollback without WAL replay creates no timeline and is unsupported.
2. **Start `data-service` in restore mode** with every listener closed, then run `pukumahi-data migrate --all` (the migration job, [§1.4](#14-provisioning-by-pukumahi-deploy) step 4) for every agent database, as an import does after loading a bundle ([§5.7](#57-restoring-one-agent-logical-export-and-import)): the restore point may predate an expand migration, and the ledger replay of step 5 and the cascade handlers expect the current schema.
3. **Enter recovery mode** for every agent, in this order, each step idempotent: set `agent_state.mode = 'recovery'` in each agent database, the one recovery flag (execution §3.1; detection in [§5.6](#56-recovery-mode-fail-closed-per-agent) does this at start if the operator has not); mint a new cursor generation for every agent in the restored `pukumahi_control`: a client presenting a cursor of any other generation gets `409 cursor_generation_stale`, re-reads from the start of the new generation and deduplicates by `result_id` ([orchestration-and-operators.md §4.6](orchestration-and-operators.md#46-replay-lookup-and-reconciliation)); clear `policy_applied_at` for every agent, delete its `deploy_current` rows and clear `enabled` on its schedules, Objectives and callbacks, since the policy of the restore point is not current ([§1.4](#14-provisioning-by-pukumahi-deploy)); set `pukumahi_control.agents.restore_pending`, unconditionally. Only when every agent is done, record the restored timeline as the baseline in `platform_state`; a crash before that leaves the old baseline, so the next start repeats these steps. Tokens need no step of their own: the signing keys are in memory and regenerated at every start (operations §2.6) and a restore always restarts the service, so every token dies and Harnesses re-exchange. Credentials issued after the restore point are unknown to the restored registry: that agent cannot authenticate until an operator issues a new one (fails closed).
4. **Restore blobs** from the blob copy and compare each agent's blob rows with the store; blobs referenced but absent (written in the last copy interval, or lost) go into the recovery report. Then **delete every stash blob**: a stash is a tar of a parked Run's scratch that nothing restores, and unblocking starts a fresh scratch (execution §5). The erasure scan reads stashes by their tar contents while they exist ([§6.1](#61-reach)).
5. **Replay the ledger's E and S records** ([§5.9](#59-erasure-and-security-replay)).
6. **Block started items, keep queued items queued, hold questions, invalidate approvals.** Each Work item `running`, `recovering`, `resumable`, `parked` or `blocked` at the restore point becomes `blocked(restore_review)` (execution §5.6); a `cancelling` item completes as `cancelled`, since its cancel was already requested; `queued` items stay `queued` (recovery mode claims nothing), and maintenance items executed by the Harness are not blocked (none is claimed until open). Open questions of parked Runs are **held**, not expired; every open or answered approval is **invalidated** ([trust-and-egress.md §3.6](trust-and-egress.md#36-permits)); no record of consumed approvals is kept, and operators re-approve what they release. Revoke every old slot binding and clear `slot_id` on the items it blocks, then create `area.reset` tasks for every area and `scratch.wipe` tasks for every slot in each agent database, which run on any slot that is not `Bound` ([§1.8](#18-slot-tasks-and-the-volume-inventory)), since the restored database no longer describes those volumes; unblocking a `restore_review` item starts a fresh scratch. The restore reports an agent `done` only after every task is acknowledged. This is the last of the steps that `restore_pending` covers: it clears the flag.
7. **Write the recovery report** (`pukumahi restore report`): the restore point, the new cursor generation, missing blobs, blocked items with their last journal entry, replayed records, any `no_target`, and the **policy diff**: where the restored egress config versions, tool declarations, price versions, schedules, Objectives, callbacks and grants differ from the operator's current files (`pukumahi deploy --plan`). Effects that Runs finished after the restore point had already made are not listed: nothing outside the database records them.
8. **Re-apply policy, review and open.** The operator runs `pukumahi deploy`, because the restore point's policy is not current (a tightening made after the restore point would otherwise be undone): it re-registers every deploy-loaded table ([§1.4](#14-provisioning-by-pukumahi-deploy) steps 8 and 9), writes the current-version pointers and sets `enabled`. Then the operator reviews and opens ([§5.6](#56-recovery-mode-fail-closed-per-agent)).

**Restore progress.** One flag per agent, `pukumahi_control.agents.restore_pending`, records that steps 4 to 6 are owed. Step 3 sets it **unconditionally**, whatever the agent's earlier history and whatever timeline number the restore produced, and step 6 clears it. Steps 4 to 6 are each idempotent, so a resume simply runs them again in order (repeating the blob comparison). `pukumahi restore` runs them, and so does the data service at every start, before any listener serves the agent, for every agent whose flag is set: a crash after step 3, or a restore done outside `pukumahi restore` and found by detection ([§5.6](#56-recovery-mode-fail-closed-per-agent)), therefore still gets steps 4 to 6. Step 5 refuses to run on an agent whose schema is not current and reports `migration_required`: the data service holds no DDL rights, so after a restore done outside `pukumahi restore` the operator runs `pukumahi-data migrate --all` and the start proceeds. `pukumahi recovery open` is refused while the flag is set. A Postgres major upgrade is not a restore and sets no flag, and `pukumahi upgrade finish` is refused while any agent has it set ([§5.10](#510-postgres-major-upgrade)); a restore after an upgrade sets it as any other.

### 5.4 The ledger

The ledger (M5) holds what a restored database cannot know: **erasures and security events**. It is **small**, **append-only**, **hash-chained**, **content-free** and **outside every database**. It is not on any hot path.

| Aspect | Design |
|---|---|
| Format | JSON Lines segments, `{seq, class, at, agent, key_hmac, body, prev_hash, hash}`; `hash = H(prev_hash ‖ canonical record)` |
| Keys | Every identifying value (subject tokens) is an HMAC-SHA-256 under `pukumahi_ledger_key`, a secret held outside every database. The ledger therefore never holds an erased subject |
| Classes | **E** erasure and redaction (two records per erasure, [lifecycle below](#e-record-lifecycle); hashed subject keys, scope, `erasure_id`); **S** security (credentials revoked or rotated, operator keys added and removed, principals disabled, roles granted and reduced (`key_added`, `key_removed`, `principal_disabled`, `role_granted`, `role_reduced`, keyed by key or principal ID), Memory `held` and `rejected` review decisions, retirements, imports). Nothing else is written per erasure: Memory's tombstone, reject and erase rows stay in the database and are not ledgered |
| Write order | **Ledger first, then the database commit that makes the change visible.** A crash between the two leaves a record for a change the database never saw, which replay applies idempotently |
| Failure | If the ledger cannot be written, the operation fails closed (erasure not started). Exception: a **restrictive** security action (revoke, erase) may be applied locally first with the operator flag `--force-local`, recorded as `ledger_pending`, and ledgered as soon as the ledger is back, alerted until then |
| Durability and independence | A volume separate from every database volume, `fsync` per record. **Shipped** to the backup target with the WAL on the same cadence (segments of 1 MiB or 60 s, `pukumahi_ledger_ship_lag`), with object lock where the target supports it: the loss of the Postgres volume does not take the ledger with it, and the loss of the host does not either once shipped |
| Retention | Indefinitely (tiny, hashed) |
| Verification | The chain is verified at service start and before every replay; a gap or a broken hash stops the start and pages |

<a id="e-record-lifecycle"></a>**E-record lifecycle (defined here; used by [§5.9](#59-erasure-and-security-replay) and [§6.2](#62-protocol)).** An erasure appends two E-records under one `erasure_id`: the **request** record, written before any `erasure_jobs` row exists (subject HMACs, selectors, scope, requester), and a **finalisation** record, appended once the loop of §6.2 has ended and before the commit that finalises the erasure (per-agent confirmed content keys of every pass, status `complete`, and for an operator subject the affected principal IDs, which are opaque). An erasure an admin cancels gets a finalisation record with status `cancelled` that carries the content keys of every pass already purged. The two E-records are the whole ledger content of an erasure. Replay applies a `complete` or a `cancelled` erasure again by content key, and **reopens an unfinalised request as a pending erasure** (one is active at a time, the rest queue): a new erasure job per agent, so scan, review and finalisation run again. The record holds only HMAC tokens, not the alias text the scan matches, so the operator re-enters the selectors (`pukumahi delete --resume <erasure_id>`) and the service accepts them only if their HMAC tokens equal the record's; replay never deletes what an operator did not confirm.

**The ledger is the only hash chain.** The tables inside the databases (`audit_events`, `auth_events`, `operator_events`, `egress_log`, `memory_decisions`) are ordinary append-only tables: rows are inserted, and no code path updates or deletes one except retention and erasure. They carry no hash chain, so a role that owns a database can rewrite them undetected; tamper evidence is claimed for the ledger alone, which holds the erasure and security records.

### 5.5 What a restore can repeat

Nothing in the platform records accepted Triggers, schedule fires, deliveries or spend outside the database. What falls between the restore point and the disaster (about 2 minutes with the archive intact, [§5.8](#58-rpo-and-rto-targets-until-measured)) is accepted risk:

| What | Effect | Handling |
|---|---|---|
| A Trigger accepted in the lost window | Unknown to the restored database; if the orchestrator submits it again it runs a second time, including any external effects the first run made | The orchestrator's correlation IDs dedupe resubmissions |
| A schedule fire in the window | The fire time is eligible again | Recovery mode disables fires; after open the missed-run policy applies, so a fire can repeat |
| An outbox delivery completed in the window | The row is `pending` again and is re-sent after open, once its callback is enabled again ([deploy-loaded state](#deploy-loaded-state)) | Receivers already deduplicate on `delivery_id` ([§3.5](#35-delivery-in-the-broker-process)) |
| Spend in the window | Unknown to the platform | The per-agent provider workspace limits bound it ([operations.md](operations.md)); the operator can compare with the provider's usage report |
| External effects after the restore point | Not recorded outside the database: the broker keeps no receipts file, so effects made by Runs that finished after the restore point are not listed and cannot be reconciled automatically | The recovery report lists blocked items; every blocked item stays blocked until an operator decides |

### 5.6 Recovery mode: fail-closed, per agent

Entered automatically; left only by an operator act.

**Detection (so that a missed manual step cannot leave an agent open).** At every start the data service reads the current timeline as the first eight hex digits of `pg_walfile_name(pg_current_wal_lsn())` (no checkpoint is forced; the function raises an error only while the server is still in recovery) and compares it with the timeline recorded in `pukumahi_control.platform_state`. A completed archive recovery creates a new timeline, and the restored `pukumahi_control` still holds the old value, so a difference means a restore happened. On a difference, for every agent and **before** any listener serves it, in this order and each step idempotent: set `agent_state.mode = 'recovery'`, mint a new cursor generation, clear `policy_applied_at`, delete the `deploy_current` rows and clear `enabled` on the logical rows, and set `restore_pending`; **last**, record the current timeline in `platform_state`. A crash part-way leaves the old baseline, so the next start repeats the loop (minting again only replaces one stale generation with another) and no agent opens without recovery mode. The timeline number is compared only with the recorded baseline, never with an earlier restore's, so a restore after a major upgrade is detected like any other. The start then runs steps 4 to 6 of [§5.3](#53-restore-procedure-fleet-to-a-point-in-time) for every agent whose `restore_pending` is set, which is how a restore done outside `pukumahi restore` ends up in the same state. `pukumahi restore` follows the same order ([§5.3](#53-restore-procedure-fleet-to-a-point-in-time) step 3) and logical import ([§5.7](#57-restoring-one-agent-logical-export-and-import)) sets recovery mode and a new generation for the imported agent itself. A rollback of the data volume that does not replay WAL is unsupported: restore only with `pukumahi restore`. The same start check refuses to serve when the server's major version differs from the one recorded in `platform_state`, until the finish step of [§5.10](#510-postgres-major-upgrade) has run.

**What recovery mode does:**

| Surface | Behaviour |
|---|---|
| Intake | Rejected `503 recovery_mode` with `Retry-After`; no obligation is accepted |
| Run claims | None: the claim transaction refuses while `agent_state.mode = 'recovery'` (execution §4.1). The registration of a Harness does not change `mode`; only `pukumahi recovery open` clears it. No model calls, so no spending |
| Schedules | Fire is disabled; catch-up is disabled; every schedule is `enabled = false` until registration |
| Outbox delivery | The broker's delivery module receives no claims for this agent |
| Maintenance, Memory | Disabled until the restore checks of MEM-11.1 pass (HNSW validity and rebuild) and the ledger replay is done |
| Tokens | Dead: the signing keys are regenerated at the restart every restore causes ([§5.3](#53-restore-procedure-fleet-to-a-point-in-time) step 3) |
| Approvals | Every open or answered approval invalidated ([§5.3](#53-restore-procedure-fleet-to-a-point-in-time) step 6); open questions are held |
| Work items | Every started item `blocked(restore_review)`; `queued` items stay queued and are not claimed |
| Read APIs, operator API | Available (operators must inspect) |

**Item review** (`pukumahi recovery review --agent A`): the list of blocked items with their last journal entry and the restore point. Bulk actions: `release` (back to `resumable`), `fail`, `leave`; single items by `pukumahi work unblock|retry|abandon`. Nothing is re-executed without an operator decision.

**Open.** `pukumahi recovery open --agent A` (role `admin`; individual principal, audited, S-record) is accepted only when the ledger replay is done, `restore_pending` is clear (an import clears it at its replay step), every slot task of the restore or import is acknowledged ([§1.8](#18-slot-tasks-and-the-volume-inventory)), policy has been re-applied since the restore (`policy_applied_at` is set: by `pukumahi deploy` after a fleet restore, by the closing step of an import) and every blocked item has a disposition or is explicitly left blocked. There is no automatic exit. Opening is per agent, so a fleet restore opens agents in priority order.

### 5.7 Restoring one agent: logical export and import

An import restores **the same agent on the same platform**. A bundle records the platform ID (from `platform_state`) and the agent ID, and import refuses a bundle whose platform ID or agent ID differs from the target's: there is no rename and no move to another platform. Two routes produce a bundle, both documented and tested:

**A. From the live platform (periodic per-agent safety copies).** `pukumahi export --agent A` pauses nothing:

1. In one held-open `REPEATABLE READ` session, call `pg_export_snapshot()` and read the blob manifest ([snapshot synchronisation](https://www.postgresql.org/docs/18/functions-admin.html): the snapshot is available "only until the end of the transaction that exported it").
2. Run `pg_dump -Fd -j 4 --snapshot=<id>` over a direct connection under the `export_import` heavy slot. `pg_dump` makes consistent exports while the database is in use and does not block readers or writers ([pg_dump](https://www.postgresql.org/docs/18/app-pgdump.html)); `-j` opens `njobs + 1` connections (counted in §2.1). The exporting session is held for at most `export_max` (4 h); it holds back vacuum in that database only.
3. Bundle: dump directory, blob manifest and blobs, the agent's registry row (no credentials, with the `agent_key` check value), the platform ID and agent ID, the schema version and extension versions, the timestamp, a manifest of hashes. Retention follows the 30-day backup rule and is listed in the erasure inventory ([§6.1](#61-reach)). The bundle carries no workspace data.

**B. From the fleet backup (agent A is damaged; the others are fine).** `pukumahi restore --agent A --to <time> --scratch`: start a scratch Postgres of the same major version and extensions, restore the base backup, replay to `recovery_target_time` with archiving disabled, `pg_dump` database `agent_A`, destroy the scratch cluster. The bundle is imported like any other. **Scratch capacity is the size of the whole cluster** (physical recovery cannot take a subset) plus WAL replay space; time is a full restore. This is the supported way to extract one agent from a backup, and the only per-agent point in time; it exists so a single agent never forces a fleet rewind.

**Import** (`pukumahi import --bundle B`, role `admin`) restores into a **new database** and switches the agent to it only when the restore has succeeded; the agent's current database is untouched until then. Import is refused while any erasure is unfinalised, queued or active, because it would replace a database an erasure has scanned; and an erasure does not start while an import is in progress (from step 1 to the end of step 9), so the exclusion holds both ways: an erasure requested meanwhile queues until the import ends. `pukumahi import --abort` ends an import that has not reached step 7 by dropping the new database.

1. **Verify the bundle, then create the new database.** Check the manifest of hashes, the platform ID and agent ID, and the bundle's `agent_key` check value against the loaded key ([§4.4](#44-credential-material-in-the-platform-additions-to-operations-37)); a bundle that fails any of them is refused and nothing is created. Then record the new name in `pukumahi_control.agents.import_db`, **create the database** `agent_A_<suffix>` and the target roles if they are absent, as §1.4 steps 1 to 3. No migrations run, and no `platform_meta` row exists yet. The agent stays `active` on its current database (a damaged one is no worse for it); what that database accepts after the bundle's timestamp is not in the new one, the lost window of [§5.5](#55-what-a-restore-can-repeat). A retired agent simply stays `retired` until the switch.
2. **Restore the dump in three passes** into the new database as the target owner role: `pg_restore --no-owner --no-acl --exit-on-error` with `--section=pre-data`, then `--section=data`, then `--section=post-data`, using a `-L` list that omits the data of `platform_meta` (its `db_uuid` belongs to the source database), the data of `deploy_current` (the current-version pointers, [§1.4](#14-provisioning-by-pukumahi-deploy)) and the extension comments. The deploy-loaded tables ([deploy-loaded state](#deploy-loaded-state)) are restored with their IDs preserved, so every reference to them (an attempt's `price_version`, a delivery's callback) holds and the post-data foreign keys create; step 9 makes the operator's current files current. No source role is needed: nothing in the dump names one, and every object belongs to the target owner. Post-data runs under the `index_build` slot: indexes, including HNSW, are **rebuilt** from definitions (logical restore does not carry index pages).
3. Write a fresh `platform_meta(agent_id, db_uuid)` with a new `db_uuid`, set `agent_state.mode = 'recovery'` (the dump comes from a live agent, so its `mode` is `normal`; this is the one recovery flag, execution §3.1) and clear `enabled` on every schedule, Objective and callback.
4. **Grant the target roles explicitly:** the runtime role's data rights on every table and sequence and the owner's default privileges, the same grants the migration job gives a fresh schema.
5. Run `pukumahi-data migrate` forward to the current schema, then `ANALYZE`. Memory's channels stay off until MEM-11.1's checks pass.
6. Restore the blob set, then **delete every stash blob** (unblocking a `restore_review` item starts a fresh scratch). No area data is carried: areas start empty. The bundle's `slot_tasks` and `slot_areas` rows are discarded and an `area.reset` and a `scratch.wipe` slot task ([§1.8](#18-slot-tasks-and-the-volume-inventory)) are created for every slot in the new database, which clear any volumes left under the same slot names.
7. **Switch.** Append an import S-record (agent ID, bundle hash) to the ledger first, so that an earlier retirement of the agent is superseded. Then, in one `pukumahi_control` transaction, set the registry row's `db_name` to the new database, its new `db_uuid` and a newly minted cursor generation, keep the old name in `previous_db`, clear `import_db`, and set `state='importing'` and `restore_pending`. The agent listener and intake answer `503 agent_importing` until step 8 ends, so the routing guard of [§4.5](#45-routing-never-crosses-databases-how-it-is-enforced) never meets a stale `db_uuid`. **An import mints no credential:** `pukumahi_control` is live and not rewound, so the agent's networks, service principals, credentials and grants are already there and the orchestrator keeps its credential. For an agent that was retired, whose credentials retirement revoked, the operator issues credentials afterwards with the ordinary credential commands.
8. **Replay and block**, which are steps 5 and 6 of [§5.3](#53-restore-procedure-fleet-to-a-point-in-time) for this agent, run by the data service as for a restore and repeated at any start while `restore_pending` is set: replay the ledger for the agent ([§5.9](#59-erasure-and-security-replay)), applying every E and S record in sequence order, latest state per key, where an E-record whose request has a live `erasure_jobs` row is skipped (an erasure queued during the import runs after it as usual); then block started items (old slot bindings revoked, `slot_id` cleared) and invalidate every open or answered approval. The flag is cleared and `state` becomes `active`. The agent stays in **recovery mode** ([§5.6](#56-recovery-mode-fail-closed-per-agent)): a per-agent import is a rewind of that agent against the rest of the platform, so the same blocking and review apply.
9. **Re-apply policy and finish.** Run the registration steps of [§1.4](#14-provisioning-by-pukumahi-deploy) for this agent from the operator's current files (step 8: egress config, tool declarations, grants, the price load and the callbacks; step 9: schedules and `agent.yaml` Objectives), so the agent's current policy is the operator's and never the bundle's, which may predate a tightening or contain a schedule since removed. Then set `policy_applied_at` and **drop the database named in `previous_db`** (if the agent had one) and clear the field. A failure here is repeated with `pukumahi import --finish`; until the old database is dropped the import is in progress for the erasure exclusion above.

A failed import before step 7 drops the new database and leaves the agent on the old one; one after it is finished, not undone, because steps 8 and 9 are idempotent.

### 5.8 RPO and RTO (targets until measured)

| | Statement |
|---|---|
| **RPO, fleet restore** | At most `archive_timeout` plus archive lag, about **2 minutes**, when the WAL archive survived the failure. If the archive was lost with the host, the RPO is the age of the last shipped state: the last base backup |
| **RPO, blobs** | The blob copy interval (60 s) plus lag: blobs written after that may be missing and are reported ([§5.3](#53-restore-procedure-fleet-to-a-point-in-time) step 4) |
| **RPO, ledger** | The ledger's own shipping lag (60 s). An erasure or revocation not yet shipped when the host is lost is the window in which its record can vanish with the database: this is stated, and `pukumahi_ledger_ship_lag` alerts on it |
| **RTO, fleet restore** | `T_base_restore (size ÷ throughput) + T_wal_replay (WAL since the base backup ÷ replay rate) + T_blobs + T_reconcile (parallel across agents, operator time for review)`. Target: **under 4 hours** to recovery mode with all agents restored at the sized data volume. Operator review is additional and is not bounded |
| **RTO, per-agent import** | `T_pg_restore (data) + T_index_build (HNSW at the agent's Fact count) + T_blobs`. Target **under 2 hours** at 10 GB with the Memory channels off; the HNSW build time at 1M vectors is not verified ([MEM-11.2, operations §10](operations.md)) |
| **RTO, per-agent from backup (route B)** | Fleet restore time plus the dump and import |

The numbers are targets, to be replaced by the monthly drill (P9). Disk sizes: 30 days of archive at 1–15 GB/day is 30–450 GB plus one to four base backups.

### 5.9 Erasure and security replay

Restore and import replay **all** security state: revoked credentials and secrets, added and removed operator keys, disabled principals, granted and reduced roles, Memory `held` and `rejected` review decisions, retirements, and erasures. An import replays the agent's whole ledger, not a suffix. Replay applies records in **sequence order** and the latest state per key decides, so an import S-record supersedes an earlier retirement of the same agent; the E-record lifecycle is in [§5.4](#e-record-lifecycle), and an unfinalised erasure request needs its selectors re-entered by the operator, verified against the record's HMAC tokens. A request that has a live `erasure_jobs` row (one requested or queued during an import, or one present in a restored `pukumahi_control`) is skipped: its E-record is not reopened beside the job. The S-records `key_added`, `key_removed`, `principal_disabled`, `role_granted` and `role_reduced` are keyed by key or principal ID, and replay applies the **latest record per key or principal**: it inserts or deletes the `principal_keys` row, disables the principal, or sets the role, in the restored `pukumahi_control`. A role reduced in March and granted again in June is the granted role after any restore, and a key removed and registered again is present. `key_added` carries the key ID and the public key, `role_granted` the principal, role and agent scope. Control-plane erasures (the pseudonymisation of operator principals, [§6.1](#61-reach)) are E-records too and are re-applied to the restored `pukumahi_control` by principal ID. Replay is **durable** (the ledger is not changed by it), **idempotent** (keyed by `(class, key_hmac)`) and happens **before** any listener, job or delivery for that agent is enabled. Where a replayed record refers to an ID the restored database no longer has or has reused, the record is applied by content key (subject token, source entry key) rather than row id and logged `no_target` if nothing matches. Approvals are not replayed: every approval is invalidated at restore or import instead. Egress policy is not ledgered: it is deploy-loaded and re-applied before recovery opens ([§1.4](#14-provisioning-by-pukumahi-deploy)).

### 5.10 Postgres major upgrade

An upgrade to a new Postgres major (`pg_upgrade`, or a dump and restore into a new cluster) is **not a restore**: no agent's data moves back in time. Cursor generations are therefore kept and no cursor goes stale. But the old major's base backups and WAL archive cannot restore onto the new cluster, and the start check of [§5.6](#56-recovery-mode-fail-closed-per-agent) must neither mistake the upgrade for a restore nor start on an unrecorded major. One operator runs this once for the platform:

1. **Plan.** `pukumahi deploy --plan` checks every registered agent's extensions against the target major (operations R-G8). Check that no agent has `restore_pending` set (finish any unfinished restore first, [§5.3](#53-restore-procedure-fleet-to-a-point-in-time)). Take a final base backup and the per-agent export bundles the operator wants as a separate way back ([§5.7](#57-restoring-one-agent-logical-export-and-import)).
2. **Stop** `data-service`. Nothing then reads or writes any database; Harnesses and runners are untouched and see the data layer as down.
3. **Upgrade** Postgres. Point WAL archiving at a new archive location: an archive belongs to one major.
4. **Finish** with `pukumahi upgrade finish` (role `admin`, run through `pukumahi-provision` with `pukumahi_admin`; audited). It reads the timeline as detection does ([§5.6](#56-recovery-mode-fail-closed-per-agent)), then in one transaction on `pukumahi_control` writes the new `timeline_id` and the new major as the baseline in `platform_state`. It mints nothing and rewinds nothing, and it is **refused while any agent has `restore_pending` set**: a restore not yet finished is completed first, on the old major, because clearing the flag here would skip its steps 4 to 6. A major upgrade is not a restore and sets no flag. Because the baseline equals the live timeline, the next start does not enter recovery mode.
5. **Migrate and repair.** `pukumahi-data migrate` for each agent, `ALTER EXTENSION … UPDATE`, and the MEM-11.1 checks with any HNSW rebuild under the `index_build` slot.
6. **Start** `data-service`, then take a full base backup of the new cluster. It is the first `restorable` backup of the new major; until then there is no restore point on it.

Orchestrators notice nothing: their cursors stay valid. The old archive and backups are kept for their retention as the way back to the old major; a restore from them is a fleet restore with the old major's binaries ([§5.3](#53-restore-procedure-fleet-to-a-point-in-time)). Skipping step 4 fails closed: a different major or timeline stops the start.

---

## 6. Erasure inside the platform

The guarantee is complete **inside the platform**; the boundary is documented in [§6.5](#65-the-guarantee-and-its-boundary). The per-agent mechanics (tombstones, deletion epochs, subject index, complete scan, re-derivation) are Memory's (MEM-9) and the operations spec's; this section is the platform coordination.

### 6.1 Reach

`pukumahi delete --subject S` (role `admin`; a `service` credential can never erase) erases across **every** agent database on the platform, not only the one that received the request, because the subject may be in any agent's Sessions, Memory, Work items, outbox or blobs. Content reached another agent only through the orchestrator, so no platform record links the copies: the subject index and the complete scan of each agent are what find them. Area files cannot be scanned, so the reset of area copies is not limited to the agents where the subject was found.

**The erasure inventory.** One table, every store that can hold text, `jsonb` or bytes. Table names are indicative; the handler classes are: *scan* (found by the complete scan, MEM-9.4), *cascade* (a derived copy deleted by the registry of MEM-9.5), *erased form* (the row stays as a marker), *clear* (one field is emptied), *content-free* (IDs, hashes, lengths and counts only; no handler). Each agent's inventory is run by one erasure job per agent database (agents in recovery mode and retired agents whose database still exists included), executed by the data service under its own `AgentTx`.

| Store | Holds | Handler |
|---|---|---|
| `session_entries`, `session_chunks` | Session entries; derived chunk text | Scan; an entry is redacted (the erased item's span is masked inside a read-result entry), chunks deleted by the cascade (MEM-9.1, MEM-9.5) |
| `facts`, `fact_sources`, `fact_usage`, `entities`, `fact_entities`, `memory_embeddings`, Observations, `objective_*` | Memory items and their derivations | Cascade registry (MEM-9.5) |
| `entity_aliases` | Alias text of Memory entities | Scan (MEM-9.4); a confirmed match is handled with its entity by the cascade registry (MEM-9.5) |
| `memory_tombstones`, `memory_decisions` | Source keys and subject HMACs; no subject text | Content-free; kept |
| `work_items` payload parts (Trigger input, `client_context`), the envelope's `correlation_id`, config and prompt snapshots | Trigger text, parts, the plain correlation ID, rendered prompts | Scan; a confirmed hit is revoked at the hold (a queued item with that payload becomes unclaimable) and then erased, the envelope's `correlation_id` cleared with the payload (the Result's keyed `correlation_hash` remains), and a queued item whose payload is erased fails `erased` |
| `results` | Fields, summary, outcome, usage, artefact references | Erased form ([orchestration-and-operators.md §3.7](orchestration-and-operators.md#37-retention-tombstones-and-erasure)), which keeps only the keyed hash of `correlation_id` (lookup hashes the presented ID the same way) |
| `deliveries` | Rendered at claim time from the stored Result or event; `last_error` can echo a receiver's text | The erased Result form applies at the next claim; `last_error` cleared |
| `human_requests` (`view`, question and answer text) | `view` copies tool arguments and the item's plain `correlation_id`, and is otherwise immutable | Scan; the view is **redactable**: erasure replaces the affected content, including that `correlation_id`, with an erased marker and keeps `view_digest` and `args_hash`; answer text is redacted |
| Idempotency store (`idempotency_keys`: key, request hash, stored response) | The stored response of an idempotent write | Scan; a matching row is deleted |
| `egress_log` | Destination and request path of effect rows; a path can contain personal data | Cascade by Run; a path that matches the subject is cleared |
| `egress_config_versions` (agent database) | The agent's egress config versions: destinations, routine effect shapes, always-allow changes | Content-free of Run content: operator-authored policy and the principal who changed it |
| `journal`, `run_bindings`, `run_segments`, `incarnations`, `session_locks`, `attempts`, `attempt_payloads`, `slot_areas`, `slot_tasks` | IDs, hashes, `args_hash`, `result_ref`, manifests of references to Session entries and blobs (a situation block is a blob the manifest references), allowlisted headers, slot identities and task kinds | Content-free (the referenced entries and blobs are covered by their own rows) |
| `audit_events`, `auth_events`, `operator_events` (agent databases and `pukumahi_control`) | IDs, hashes, lengths; the governed `source` address; a correlation ID only as its keyed hash (`correlation_hash`, [orchestration-and-operators.md §10](orchestration-and-operators.md#10-audit-model)) | Content-free except `source` (*clear* for an operator subject's `principal_id`); the plain correlation ID is never in these rows, so nothing there needs rewriting for an erased item |
| `principal_keys` | Operator public keys | Content-free; kept (a public key is not personal data) |
| `session_key` of a keyed thread | A caller-chosen string that can be an email address ([orchestration-and-operators.md §6](orchestration-and-operators.md#6-trust-across-agents)) | Content-free: stored only as a keyed hash (HMAC under the agent's `agent_key`, [§4.4](#44-credential-material-in-the-platform-additions-to-operations-37)) from the start; lookups hash the presented key the same way. Nothing is replaced at erasure |
| `memory_scopes.key` | The identifier of a subject or thread scope, stored as the same keyed hash | Scan by hash: the scan hashes the subject's alias tokens under `agent_key` and compares; a confirmed match deletes the scope's items (MEM-9.4). No plain key is ever stored. This is the one classification, here and in MEM-9.4 |
| `agent_grants` (`runtime`), `ingress_grants` (`read_scopes`, `write_scopes`), in `pukumahi_control` | `subject` scope keys, hashed with `agent_key` at load ([§4.8](#48-the-runtime-half-of-grantsyaml-and-the-grants-tables)); every retained version | Scan by hash as `memory_scopes.key`; a confirmed match purges the superseded versions that hold it, and the active version is operator policy, removed by editing `grants.yaml` and running `pukumahi deploy` |
| `principals` | `display_name`, `contact` | Pseudonymised for an operator subject; `principal_id` and `credential_id` kept; ledgered and replayed ([§5.9](#59-erasure-and-security-replay)) |
| Blob store and `blobs` | Uploads, artefacts, stashes, request and response payload blobs, situation blocks | Scan, including the contents of a stash's tar. Deleted per agent; erasure overrides expiry and pins **except** the backup copy ([§6.5](#65-the-guarantee-and-its-boundary)); GC removes the bytes. A stash blob is deleted when it is unpinned, and restore and import delete every stash blob. A blob the scan cannot read is listed in the coverage report and needs an operator disposition before the erasure is `complete`: delete it, or keep it with a recorded reason; the kept ones are listed in the boundary ([§6.5](#65-the-guarantee-and-its-boundary)) |
| Workspaces: scratch, stashes | Files of running or parked Runs | Scratch is deleted at Run end and a stash at unpin; the hold's cancel deletes them at once ([§6.2](#62-protocol) step 4) |
| Workspaces: area copies | Cloned repositories and files, and whatever Runs wrote in them; neither scanned nor reviewed | Reset on **every** agent of the platform by `area.reset` slot tasks that run when a slot is not `Bound` ([§1.8](#18-slot-tasks-and-the-volume-inventory)): at the close of the first review, again for every slot of an agent at its hold, and again for a slot a wait-set Run unbinds from or ends on |
| Per-agent export bundles and fleet backups | Everything above | Outside the guarantee until expiry ([§6.5](#65-the-guarantee-and-its-boundary)) |
| The ledger | Hashed keys only ([§5.4](#54-the-ledger)) | Records that an erasure happened, not whom |

The conformance test (P28) enumerates every table of the agent databases and of `pukumahi_control` that has a `text`, `jsonb` or `bytea` column and fails unless the table is in this inventory with a registered handler or a `content-free` classification. Every *scan*-class table is read whole by every pass ([§6.2](#62-protocol) step 2); there is no other scan mode. The Memory registry (MEM-9.5) supplies the cascade handlers of the Memory and Session tables.

### 6.2 Protocol

The procedure is Memory's ([MEM-9.7](memory.md)); this is the platform coordination. It is a loop of passes. Each pass scans without a hold, the operator reviews, and only agents with confirmed hits are held. **One erasure is active per platform; further requests queue** and start in order.

1. **Request.** The operator API computes the subject's token set (normalised alias tokens and bigrams, HMAC'd as in MEM-9.4) and writes the request **E-record** to the ledger first ([§5.4](#e-record-lifecycle); `erasure_id`, `subject_hmacs`, scope, requester principal), then an `erasure_jobs` row in `pukumahi_control` (`queued` while another erasure is active or an import is in progress, [§5.7](#57-restoring-one-agent-logical-export-and-import)). If the subject matches operator principals, the control-plane step of §6.1 is run.
2. **Scan, no hold.** Each pass runs one child job per registered agent, **held or not** (the scan only reads), as a leased maintenance Work item of kind `erasure` in that agent's database (so it follows execution §4.7: epochs, one writer per scope), in the `scan` heavy slot ([§2.5](#25-maintenance-and-heavy-jobs)), **executed by the data service itself**: it runs in any agent state, recovery mode included, and the Harness's incarnation does not touch it (execution §3.3). **Every pass scans all retained content**: every scan-class table of [§6.1](#61-reach) in each agent database and in `pukumahi_control`, whole, and every blob including the tar contents of stashes. There is no cutoff and no delta: a row written or committed after the scan took its snapshot is found by the next pass, and the loop cannot end on a pass that began before the wait set below was satisfied. Each job lists its candidates: subject-index hits and scan hits.
3. **Review.** The operator reviews the hits of all agents in one review and confirms or rejects each. Nothing is held or revoked until a hit is confirmed. An agent without a confirmed hit is never held. The coordinator emits `erasure.review_ready` when a pass's hits await review ([operations.md §1.14](operations.md#114-no-progress-guard-and-schedule-suspension)). The closing of the first review also creates the `area.reset` slot tasks for every slot of every agent ([§1.8](#18-slot-tasks-and-the-volume-inventory)); each runs when its slot is not `Bound`.
4. **Hold and revoke.** For each agent with confirmed hits, one agent-database transaction sets the hold (claims stop), **revokes the confirmed set** (Memory items tombstoned and hidden from reads; a Result served in its erased form with its deliveries paused; a queued Work item's payload unclaimable; a request view masked; an artefact reads `410`) and cancels every non-terminal Run (running, cancelling, recovering, parked, blocked, resumable) with the one reason `erased`, writing in the same transaction the `scratch.wipe` task of each slot those Runs held and an `area.reset` task for every slot of the agent ([§1.8](#18-slot-tasks-and-the-volume-inventory)), because Runs also write into areas. Cancelling deletes the Runs' scratch and stashes ([execution.md §2](execution.md#2-workspace-persistent-areas-and-scratch)). Redaction and `--session` erasure take the same hold, area reset included ([MEM-9.7](memory.md)). There is no human step inside the hold; the coordinator emits `erasure.agent_held` ([operations.md §1.14](operations.md#114-no-progress-guard-and-schedule-suspension)), and `pukumahi_erasure_hold_age` alerts at 15 minutes.
5. **Purge and release.** The confirmed hits are purged in batches with their cascade (MEM-9.5). The hold on an agent is released when that agent's purge commits. `VACUUM` and the BM25 `REINDEX` then run under the `purge` heavy slot ([§2.5](#25-maintenance-and-heavy-jobs)), which is exempt from quiet-hours windows, and still gate `done`.
6. **Repeat** from step 2. The loop ends when a review closes with no confirmed hit, provided the **wait set** was satisfied when that pass started: every `area.reset` task of every agent acknowledged (those created at the close of the first review, by holds, and by the rule below) and every Run that was non-terminal on any agent when the first review's tasks were created has ended (scratch deleted at Run end, stash at unpin). The set of Runs is fixed at that moment, not recomputed; a slot with an open task is bound to no Run, so a Run that starts later starts from a reset area. A slot that a wait-set Run unbinds from or ends on (a force-cancel included) gets a new `area.reset` task in the transaction that unbinds or ends the Run, since that Run may have written pre-reset content into the area; the end condition waits for those acknowledgements too. The first pass precedes the tasks (they are created at the close of the first review), so a second pass always follows it, even when the first review confirms nothing; while the wait set is not satisfied the service waits, then runs another pass. `pukumahi delete --force-cancel` (role `admin`) cancels the wait set's Runs instead of waiting, and `--agent <a>` limits that to one agent's Runs. If repeated passes keep confirming hits that come from an upstream source (a commit author still in a repository the areas are cloned from), the operator erases the subject upstream or cancels the erasure. An admin may cancel the erasure while no agent is held; hits already purged stay purged and the cancellation records them ([§5.4](#e-record-lifecycle)).
7. **Finalise.** The finalisation E-record is written to the ledger (status `complete` with the confirmed content keys of every pass; a cancelled erasure gets status `cancelled` with the content keys of every pass already purged, and replay applies them), then the finalising commit.
8. **Completion** is reported per agent (`done`, `done_with_exclusions: [...]`) and for the erasure as a whole. An agent is `done` only when its job is finalised, its `VACUUM` and `REINDEX` have finished, and every slot task and volume of its inventory is acknowledged; it is `pending` while its job has not finished or a task is outstanding (for example its Harness is stopped), and the erasure is not `complete`. This holds for unaffected agents too: they are `done` when their area tasks are acknowledged. A retired agent holds nothing pending: its items were cancelled and its volumes deleted at retirement ([§1.4](#14-provisioning-by-pukumahi-deploy)); a deploy that removes a slot or area closes its open tasks ([§1.8](#18-slot-tasks-and-the-volume-inventory)). Every blob the scan could not read needs its disposition before `complete`, and `erasure.complete` is emitted when the erasure is `complete`. The completion report states the boundary of [§6.5](#65-the-guarantee-and-its-boundary): areas are cloned from upstream sources, so the operator must erase the subject upstream.
9. **Re-run after restore.** The E-records are replayed ([§5.9](#59-erasure-and-security-replay)).

### 6.3 Governed references

**No erasure event of its own.** The platform sends no erasure callback. An orchestrator learns of an erasure through the `pukumahi.result.erased` event delivered for each erased Result ([orchestration-and-operators.md §3.7](orchestration-and-operators.md#37-retention-tombstones-and-erasure)), and the operator through the erasure alert events (`erasure.review_ready`, `erasure.agent_held`, `erasure.complete`, defined in [operations.md §1.14](operations.md#114-no-progress-guard-and-schedule-suspension)); a receiver uses `pukumahi.result.erased` to erase its own copies.

**Governed references.** Recommended over copies. An artefact is a blob with an `artefact_id`; the intake listener serves it at `GET /v1/artefacts/{artefact_id}` under the caller's bearer token and grant ([orchestration-and-operators.md §5](orchestration-and-operators.md#5-artefact-export)); there is no signed link. Whoever outside the platform only needs to look is given the artefact ID and reads it with their own credential, so the content stays inside the platform's deletion, grants and backup boundary; erasing the artefact makes the read `410 Gone` for everyone at once. Content that must reach another agent moves as a `blob` part of a Trigger; no agent reads another agent's storage. Copies of text in Results remain possible; the receiving agent's scan finds them.

### 6.4 Within a restore or import

Erasures requested after the restore point or a bundle are replayed by the E-records ([§5.9](#59-erasure-and-security-replay)). Per-agent bundles and fleet backups contain erased data until they expire (30 days by default, M-5); the documentation says so.

### 6.5 The guarantee and its boundary

Inside the platform, access to confirmed erased data is revoked when its agent is held (tombstone filters, erased forms) and the bytes are removed by the jobs above; a hit that is not yet confirmed stays readable, and content written after a pass's scan snapshot stays readable until the next pass finds it. **Outside the guarantee**, documented to operators:

| Outside | Why | What the platform does |
|---|---|---|
| Backups, per-agent exports, the WAL archive, copied blobs and shipped ledger segments | Immutable until expiry (30 days) | Replays E-records after any restore or import; lists them in the inventory |
| The orchestrator's stores (n8n execution data, Wait-node state) and recipients of deliveries | Copies the platform handed over | `pukumahi.result.erased` per erased Result; governed references; documentation of the integration |
| Data already sent to a model or embedding provider | Out of the platform's reach | Nothing |
| Operator-held files outside the workspace | Not platform state | None |
| The Harness's acknowledgement of a slot task | `area.reset` and `scratch.wipe` are executed and acknowledged by the Harness, which the platform does not trust ([trust-and-egress.md §0.3](trust-and-egress.md)) | A compromised Harness can acknowledge without resetting, and the erasure then reports `done` while area files remain. A buggy Harness is caught at the next bind by the identity check ([execution.md §5.5](execution.md#55-workspace-identity-and-incarnation-check)); a compromised one is not. This is the boundary of the guarantee for workspaces |
| Area copies refilled from an upstream | Areas are cloned from upstream sources and also hold what Runs wrote in them. Erasure resets the platform's copies; a later clone or fetch from an upstream that still contains the subject is new ingestion, and population is not serialised against erasure | The completion report says so; the operator must erase upstream |
| Blobs the scan cannot read and the operator kept | The scan cannot see their content | They are listed here with the operator's recorded reason; deleting them is the alternative disposition |

---

## 7. Application document store (Later)

Later: a scoped per-agent store of JSON documents under grants, for Applications that need structured data of their own. It is not part of the current design: no table, endpoint, grant, quota or erasure path exists for it, and it is not in the roadmap's milestones. It is designed when an Application needs it.

---

## 8. Acceptance tests and verification plan

Each is a named test; failures change the design, not the test. "Real Postgres" means a throwaway cluster (testcontainers). Identifiers are stable; gaps are removed tests.

| # | Test |
|---|---|
| P1 | Routing property test: 20 agents, randomised interleavings of operations on `pool_max = 1`; every row appears only in its agent's database |
| P2 | Forged routing: a token for A with path, body, query and header naming B; each is ignored or rejected; no byte of B is read or written |
| P3 | Layer independence: (a) wire the resolver to the wrong pool with L2 and L3 on: Postgres refuses; (b) with L2 weakened (grant `CONNECT` on all), L3 aborts the transaction and increments `pukumahi_routing_violation` |
| P5 | Nightly canary: a marker row per agent through the API; direct connection proves no marker elsewhere |
| P6 | Connection budget: `pukumahi deploy --plan` refuses a 21st agent; an agent that opens 100 parallel requests is capped at its pool and gets `429`/`503 db_busy`, and the other 19 keep their latency |
| P7 | Abusive-agent load test (R-G6): one agent at 10× its limits (writes, intake, vector queries, index build) while 19 run at target; none of the 19 exceeds its stated degradation limit; the abuser hits quota or `429` |
| P8 | Blob copy: kill the copier mid-interval and restore; blobs written in the last interval are reported missing, all others verify by checksum; a long base backup does not delay the copy; a base backup whose start time is ahead of the blob high-water mark is not offered by `pukumahi restore`; GC and erasure leave the backup copy until retention |
| P9 | Restore drill (monthly): `pukumahi restore --to <time>` into a new cluster; per-agent route B; per-agent import with the HNSW rebuild; measure RTO; confirm recovery mode, the new cursor generation, blocked items, invalidated approvals and reset areas |
| P10 | Restore state: after a restore no intake, claim, schedule fire or delivery happens before open; a Result cursor of the old generation gets `409 cursor_generation_stale` and the new generation re-read dedupes by `result_id`; a second restore, from a backup older than the first, yields a generation different from the first; a per-agent import replaces that agent's generation and stales its cursors; every approval open or answered at the restore point is invalid afterwards and the item must be re-approved; open questions are still held; `queued` items are still queued and a Harness that re-registers after the restore claims nothing until `pukumahi recovery open`; a Trigger accepted in the lost window can be accepted again; after a fleet restore the restored egress config versions, tool declarations, price versions, schedules, Objectives, callbacks and grants are history or not current: the `deploy_current` rows are gone, every schedule, Objective and callback is `enabled = false` with its runtime state (a schedule's suspension and last fire, an Objective's checklist, a callback's pending deliveries) intact, `policy_applied_at` is cleared for every agent, nothing is allowed, fired or delivered from them, pending deliveries resume once `pukumahi deploy` enables the callback, `pukumahi recovery open` is refused until `pukumahi deploy` has run, and the recovery report shows the policy diff (an `auto_effects` entry removed after the restore point is removed again by `pukumahi deploy`); a restore point before an expand migration is migrated (`pukumahi-data migrate --all`) before the ledger replay, and the replay meets the current schema; a restore interrupted after step 3, or done outside `pukumahi restore`, has steps 4 to 6 run at the next start for every agent whose `restore_pending` is set, and `pukumahi recovery open` is refused until the flag is clear; every token issued before the restore is dead after it |
| P12 | `pg_wal` pressure: fail the archive; stage cutoffs 1 to 3 fire at their thresholds; runway alert fires first |
| P13 | Ledger: kill the data service between ledger append and database commit of an erasure and of a revocation; chain verification; a corrupted record stops start; shipping lag alert; a restore to a point before `pukumahi operator key remove`, `pukumahi operator disable` or a role reduction brings the row back, and replaying the `key_removed`, `principal_disabled` or `role_reduced` record deletes or demotes it again; an admin demoted in March and promoted again in June, and a key removed and registered again, keep the later state after a restore to September (replay applies the latest `role_granted`, `role_reduced`, `key_added` or `key_removed` per principal or key) |
| P14 | Detection: a PITR restore changes the timeline read from `pg_walfile_name(pg_current_wal_lsn())` (no `CHECKPOINT` is forced and the control role holds no `pg_checkpoint` membership); the data service enters recovery mode for every agent before any listener serves; an import enters it too; the service is killed part-way through the per-agent loop of §5.6 (after some agents are set and before the timeline baseline is recorded): the next start repeats the loop and no agent opens without recovery mode; the service is killed after step 3 of a restore, and a restore is done with no `pukumahi restore` at all: the next start runs steps 4 to 6 for every agent whose `restore_pending` is set and `pukumahi recovery open` is refused until it is clear; a second restore after an earlier one, and a restore after a Postgres major upgrade, whose new cluster reaches the same timeline number as the earlier restore, both set the flag and run steps 4 to 6 for every agent |
| P15 | Erasure loop: a subject present in A and B with no platform link between them and absent from C, and C holding an area copy of a repository that contains it; pass 1 scans every agent (none is held yet; a stash blob containing the subject is found) and the operator reviews the hits of all agents; an unconfirmed hit is neither revoked nor purged; only A and B are held, and in the hold transaction the confirmed set is revoked (a Result served in its erased form with deliveries paused, a queued payload unclaimable, a request view masked), every non-terminal Run of A and B is cancelled with the one reason `erased`, its scratch and stash deleted, and the `scratch.wipe` tasks and an `area.reset` task for every slot of A and B are committed with the cancel; C is never held by pass 1; the hold on an agent is released when its purge commits; while pass 1 was under review A's still-running Run produced a Result that the orchestrator forwarded to C, C's Run applied it inside its area clone after C's area was reset, and pass 2 (a full scan of all retained content, held agents scanned too) finds the Trigger payload, the operator confirms it, C is held, revoked, purged and released, and C's slots are reset again before the loop can end; a further pass whose review closes with no confirmed hit ends the loop; a transaction that commits a row naming the subject after pass 1's snapshot is found by pass 2, which scans everything, however long that transaction was open; the close of the first review creates the `area.reset` tasks and fixes the wait set (every Run non-terminal at that moment, a Run that copied pre-reset area content into scratch and was held included); a Run that starts afterwards is not in the set and starts from a reset area, since a slot with an open task is bound to no Run; a wait-set Run on an unheld agent that unbinds from a slot or ends on it gets a new `area.reset` task for that slot in the same transaction and the loop waits for its acknowledgement; the loop does not end while a task is unacknowledged or a Run of the wait set is live, and a first review that confirms nothing is still followed by a second pass; `pukumahi delete --force-cancel` ends the wait set's Runs and `--force-cancel --agent A` only A's; hits that keep being confirmed from an upstream source end only when the operator erases upstream or cancels; an area refilled from an upstream that still contains the subject after the erasure is outside it, and the completion report says so; a second erasure requested meanwhile queues and starts after the first finalises, and one requested while an agent is `importing` queues until the import ends; `VACUUM` and `REINDEX` run afterwards under the `purge` slot and the scan under `scan`, both also during quiet hours, and the erasure is `done` only after they finish; every area of every agent, C included, is reset by `area.reset` tasks that run when each slot is not `Bound`, and the erasure is `done` only after their acknowledgements (a stopped Harness leaves it `pending`); a hold older than 15 minutes alerts; an erasure cancelled during pass 2 after pass 1 purged hits writes a finalisation record with status `cancelled` that carries the content keys of pass 1, and a later restore to an earlier point or import of an older bundle purges them again; erasure of an operator subject pseudonymises the principal's display name and contact and clears `source` in `pukumahi_control` and in every agent's `audit_events`, keeping IDs; a restore replays all of it and reopens an unfinalised request as a pending erasure that needs its selectors re-entered |
| P16 | Intake: a flood on the intake listener does not slow the agent listener; a `service` token is refused on every approve, erase, restore and recovery route; a runtime token is refused on intake and operator; each audience refuses the others' tokens; the trust stamp is the credential kind's and nothing the sender claims. Operator sign-in: a signature by a key that is not registered, an assertion altered after signing, one whose `issued_at` is more than 60 s from the server's clock in either direction, one for another key, one naming another platform ID and one naming another listener are refused, and the route needs no earlier call and writes no database row; an assertion replayed inside its window yields a token (the documented residual) and one outside it does not; a hostile server that relays the platform ID of a platform the operator has already pinned is refused by the CLI because that ID is pinned to another server, and on first use of a server the CLI prints the ID and pins nothing until it is confirmed; the claims of an operator token are `sub`, `aud`, `jti`, `exp` and `kid`; removing a key refuses a token already minted under its `kid` on the next request; disabling the principal refuses its tokens on the next request; a lost key is replaced by an admin registering a new one. Service principals: a `service` credential rotated while an item it submitted is parked, with the router restarted, lets the new credential retry the submission, cancel the item and read its Result with `results.read:own`, while another principal of the same agent still gets `403` or `404` for it; an `ingress_scopes` entry keyed by principal still applies to a Trigger sent with the rotated credential, and one for another principal does not |
| P17 | Delivery module: a `failed` Result is delivered with the Harness stopped; duplicate delivery is harmless to a deduplicating receiver; a broker restart re-claims lapsed deliveries; a slow receiver does not delay tool proxying |
| P22 | The Harness opens no inbound port (a port scan of every Harness container finds none), and an Extension that tries to bind a listener or register an inbound path is refused at `pukumahi deploy` |
| P23 | Delivery rendering: a redaction applied after a Result was delivered takes effect on a replay; the claim response is the final request, and the broker's container holds no database credential and no template engine; `event` deliveries are rendered the same way |
| P24 | Runtime network attach: `pukumahi deploy` of a new agent connects `data-service` and `broker` with `docker network connect` and neither restarts; existing Harness streams and tokens survive; the agent listener binds only on registered `harness-net-*` subnets; a recreate followed by `pukumahi deploy` restores every attachment; an agent added with new secrets (role passwords, broker secrets) is picked up from the shared secrets directories on rescan with no container recreated **[INFERENCE: Compose behaviour]** |
| P25 | Postgres major upgrade: after the procedure of §5.10 the start does not enter recovery mode, every agent's cursor generation is unchanged and no cursor is stale; starting without `pukumahi upgrade finish` stops the start; `pukumahi upgrade finish` is refused while any agent has `restore_pending` set (an interrupted restore is completed first, and finishing the upgrade clears no flag); a restore after the upgrade, whose recovery reaches a timeline number that an earlier restore on the old major also produced, is detected and sets `restore_pending` for every agent, so steps 4 to 6 run and recovery open is refused until they finish; the first base backup of the new major becomes `restorable` |
| P26 | Logical import: an import of a bundle of the same platform and agent restores into a new database with `--no-owner --no-acl --exit-on-error` in three passes and needs no source role; objects belong to the target owner and the runtime role holds every grant, sequences and default privileges included; the bundle's `db_uuid` and the extension comments are left out and a fresh `db_uuid` is in; a bundle with a different platform ID or agent ID, a corrupt manifest or an `agent_key` check value that differs from the loaded key is refused before anything is created; an import is refused while any erasure is unfinalised, and an erasure requested while an import is in progress queues until the old database is dropped, and the replay does not reopen its request beside the queued job; until the switch the agent keeps serving on its old database, a failure before the switch (a corrupt dump, a killed `pg_restore`) and `pukumahi import --abort` drop the new database and leave the agent `active` on the old one unchanged, and a damaged old database is never dropped first; at the switch `db_name`, `db_uuid` and the cursor generation change in one transaction and the agent answers `503 agent_importing` until replay and blocking end, the Harness trips no routing guard and `pukumahi_routing_violation` stays at zero; the old database is dropped only after the policy re-registration, and a failure there is repeated with `pukumahi import --finish`; a bundle holding a completed model call imports (its price version is restored with the same ID, and the post-data foreign key creates); the bundle's schedules, Objectives and callbacks are `enabled = false` with their runtime state intact and the `deploy_current` rows are not restored, and the import ends by re-running steps 8 and 9 of §1.4, so an `auto_effects` entry or a schedule removed before the import is still removed afterwards and `pukumahi recovery open` needs `policy_applied_at`; a bundle whose schema is older is migrated forward after the restore; every stash blob is deleted; the bundle's slot tasks are replaced by fresh ones; no credential is minted and the orchestrator's `service` credential still works afterwards; replaying the ledger in sequence order re-applies an erasure finalised before or after the bundle was taken, does not re-apply the retirement of an agent that the import S-record superseded, and changes nothing when run twice; every import ends with `agent_state.mode = 'recovery'` and a new cursor generation, and a Harness that registers claims nothing until `pukumahi recovery open` |
| P27 | Slot tasks: an erasure or restore is `done` only after the Harness acknowledges every `area.reset` and `scratch.wipe`; with the Harness stopped it stays `pending`; the tasks live in the agent database and the acknowledgement, the new `slot_areas` identity and `acked_at` commit together, as do a hold's cancel, its `scratch.wipe` tasks and its `area.reset` task for every slot of the held agent (a crash between them is injected); a slot with an open task is bound to no Run; after a restore or import the tasks run on slots of items now `blocked(restore_review)` without those items ending, and `pukumahi recovery open` is then possible; a deploy that lowers the slot count or removes an area, and `pukumahi agent retire`, delete the orphaned volumes directly and their inventory rows, and a volume whose deletion failed keeps the agent `pending`; a deploy that removes a slot or area closes its open tasks, so none stays unacknowledgeable; `pukumahi agent retire` cancels the agent's non-terminal items (a correlated item gets its `cancelled` Result) and an erasure in progress is not left waiting on them; a Harness that acknowledges without resetting is caught by the next bind's identity check |
| P28 | Erasure inventory: the conformance test fails when a table with a `text`, `jsonb` or `bytea` column in an agent database or `pukumahi_control` is absent from the inventory of §6.1, and every scan-class row, whatever its table, is found by every pass (a `human_requests` row, an Objective checklist and a row of any scan-class table created after pass 1 are found in pass 2); erasure reaches `human_requests.view`, the plain `correlation_id` of the `work_items` envelope, `egress_log` paths and the idempotency store of a seeded subject, and redaction leaves `view_digest` and `args_hash`; the erased Result form keeps only the keyed hash of `correlation_id` (a lookup by the presented ID still finds the tombstone) and audit rows never hold the plain ID; no `session_key`, `memory_scopes.key` or grant scope key is stored in plain form in a seeded database, `agent_grants`, `ingress_grants` or a dump, a lookup by the presented key finds the row, a subject whose identifier is a scope key is found by the scan through its hash, and a confirmed match deletes the scope's items and purges the superseded grant versions that hold it; a blob the scan cannot read blocks `complete` until an operator disposition (delete, or keep with a reason) is recorded, and a kept one appears in the boundary |
| P29 | `agent_key` check: starting an agent with a missing, regenerated or different key file makes every listener answer `503 agent_key_mismatch` and raises `pukumahi_agent_key_mismatch`, while the other agents are unaffected; a retried Trigger never gets `202` instead of `200` because of a silently new key; an import refuses a bundle whose check value differs from the loaded key's |

---

## 9. External facts relied on

| Fact | Source |
|---|---|
| `SET LOCAL` lasts only till the end of the current transaction | [SET](https://www.postgresql.org/docs/18/sql-set.html) |
| `NOTIFY` queue (8 GB): a full queue fails `NOTIFY` transactions at commit; a listening session in a long transaction blocks cleanup | [NOTIFY](https://www.postgresql.org/docs/18/sql-notify.html) |
| Advisory locks at session and transaction level; `pg_locks.database` | [explicit locking](https://www.postgresql.org/docs/18/explicit-locking.html), [pg_locks](https://www.postgresql.org/docs/18/view-pg-locks.html) |
| Continuous archiving restores an entire cluster, not a subset; a full `pg_wal` file system causes a PANIC shutdown; archive failure accumulates WAL; `archive_timeout`; incremental backups; recovery targets; a new timeline after recovery | [continuous archiving](https://www.postgresql.org/docs/18/continuous-archiving.html), [WAL config](https://www.postgresql.org/docs/18/runtime-config-wal.html) |
| `pg_export_snapshot` is valid until the exporting transaction ends; `pg_database_size` | [admin functions](https://www.postgresql.org/docs/18/functions-admin.html) |
| `pg_dump` is consistent under concurrent use, `-j` uses `njobs + 1` connections, `--snapshot` | [pg_dump](https://www.postgresql.org/docs/18/app-pgdump.html) |
| `CREATE DATABASE` and `CREATE TABLESPACE` synopses have no size limit; `CONNECTION LIMIT` is approximate and not applied to superusers or background workers | [CREATE DATABASE](https://www.postgresql.org/docs/18/sql-createdatabase.html), [CREATE TABLESPACE](https://www.postgresql.org/docs/18/sql-createtablespace.html) |
| `max_connections` default 100; `reserved_connections`; `temp_file_limit`; `maintenance_work_mem` | [connection](https://www.postgresql.org/docs/18/runtime-config-connection.html), [resource](https://www.postgresql.org/docs/18/runtime-config-resource.html) |
| `max_slot_wal_keep_size` default `-1` (unlimited retention by slots) | [replication settings](https://www.postgresql.org/docs/18/runtime-config-replication.html) |
| `ALTER ROLE … SET` applies a configuration default to a role | [ALTER ROLE](https://www.postgresql.org/docs/18/sql-alterrole.html) |
| A running container can be connected to a further network | [docker network connect](https://docs.docker.com/reference/cli/docker/network/connect/) |
| CloudNativePG recovery bootstraps a **new** cluster, not in place; physical backups only, `pg_dump` is not managed; a separate `walStorage` volume; a single cluster per database is the vendor recommendation | [recovery](https://cloudnative-pg.io/docs/1.31/recovery/), [backup](https://cloudnative-pg.io/docs/1.31/backup/), [storage](https://cloudnative-pg.io/docs/1.31/storage/), [FAQ](https://cloudnative-pg.io/docs/1.31/faq/) |
| `pg_restore` has `--exit-on-error` and `-L` list files that select which archive entries are restored; `pg_walfile_name` maps an LSN to a WAL file name whose first eight hex digits are the timeline | [pg_restore](https://www.postgresql.org/docs/18/app-pgrestore.html), [admin functions](https://www.postgresql.org/docs/18/functions-admin.html) |

Not verified against a primary source (**[INFERENCE]**), each a test in §8: the full-page-write multiplier of the WAL volume; the shared notification queue's cross-database coupling (the no-`LISTEN` rule is conservative either way); that Compose keeps runtime network attachments across a restart, does not recreate an unchanged container, and shows files added to a mounted secrets directory to the running container (P24); that `pg_restore --no-owner --no-acl` with a `-L` list that omits extension comments restores without any source role or extension-owner privilege (P26); that the control role may execute `pg_walfile_name` and `pg_current_wal_lsn` by default, and that `pg_current_wal_lsn` returns the post-promotion timeline's position without a checkpoint (P14, P25); the broker's request count per Run (§0.4); HNSW build time at 1M vectors; Docker Desktop on macOS network behaviour for runtime attachment.

---

## 10. Interfaces required from other designs

| From | Needed | Used in |
|---|---|---|
| Execution (§5.6, §3.1, §3.3, §2) | The `restore_review` block reason and `agent_state.mode = 'recovery'`, which the claim transaction refuses while set and which only `pukumahi recovery open` clears; the runner operations `area.reset` and scratch wipe that slot tasks drive, their execution on any slot that is not `Bound`, and the rule that a slot with an open task is bound to no Run; the runner's `hello` carrying the agent's cursor generation, so that a restored or imported agent resets the runner's controller state; scratch and stash deletion when a Run is cancelled; the exclusion of data-service-executed job kinds from the incarnation predicate | §1.8, §5.3, §5.6, §6.1 |
| Execution (§4.7) | The maintenance Work-item kind `erasure` | §6.2 |
| Memory (MEM-9, MEM-11.1) | The erasure procedure (MEM-9.7) and its job entry points: subject index, complete scan (stash contents included), revoke and purge of confirmed hits, `VACUUM` and `REINDEX`; the cascade handlers of the inventory; the restore checks | §5.6, §6 |
| Orchestration | Results and Result cursors that carry the agent's opaque cursor generation, compared for equality, and `409 cursor_generation_stale` on the Results API; the `deliveries` transport table with kinds `result` and `event`; service principals that own work, and callbacks that are deploy-loaded per agent into the agent database | §3.1, §3.5, §4.2, §5.3, §5.10 |
| Operations (§6) | The alert rules of §2.7 rendered by `pukumahi deploy` | §2.7 |
| Trust and egress (§5, §2, §3.6) | The broker, its listeners and the per-slot and per-agent networks of §1.3, the broker's authorise, log and binding calls and its fetch of tool declarations and egress config on the internal API (the per-agent egress config versions live in the agent database, and an always-allow answer commits the new version in one agent-database transaction; approval consumption is checked by the data service when the broker presents a call), its per-agent limit of 8 authorisation and completion calls in flight and the `503 retry_later` it returns before forwarding on a data-service `429` (a completion after forwarding is retried, never answered `retry_later`), the rule that authenticated outbox delivery is not subject to tool sink rules, the invalidation of every open or answered approval at restore and import, and the rule that restored or imported egress config versions are history and the current-version pointer is set only by deploy (`pukumahi deploy`) before recovery opens | §0.4, §1.3, §3.1, §3.5, §5.3, §5.7 |

---

## 11. Open

| Item | Milestone | What is left |
|---|---|---|
| Runtime network attach under Compose | M1 | P24 verifies `docker network connect` behaviour and the reconnect after a recreate |
| Public listeners and an ingress gateway | Later | Built only when a source must reach the platform directly; the data service's intake listener is the only inbound path until then |
| Operator SSO and two-person rules for `recovery open` and `erase` | Later | Individual principals obtaining each 15-minute token with a signed login assertion made with a registered key pair (`pukumahi login`) are decided; single sign-on and quorum approvals are built when asked for |
| Ledger with more than one data-service replica | M5 | One writer per segment with merged sequence, or one owning replica; the service runs with one replica until decided |
| Backup tool | M7 | Raw `pg_basebackup` and scripts, pgBackRest, WAL-G or Barman Cloud; the requirements are fixed (§5.2) |
| HNSW rebuild time at 1M vectors and the per-agent import RTO | M7 | A target, not a number (§5.8) |
| Erasure outside the platform (orchestrator stores, recipients) | M7 | `pukumahi.result.erased` per erased Result is the notification; whether n8n or Kestra integrations are shipped is not decided |
| Postgres major version | M0.5 | TD-2; [operations.md §2.9](operations.md#29-extensions-and-the-postgres-version): pgvector 1.0.0 is available for PostgreSQL 18 and 19 on CloudNativePG, so the major version is chosen on its own merits. Links here are to PostgreSQL 18 |
| High availability of Postgres | Later | Compose has single instances; CloudNativePG gives replicas and failover, not defined here |
| `tablespace-quota` profile: a tablespace per agent on a bounded file system (a PVC, an XFS project quota) as a physical backstop to the service quota | Later | Its test: a full tablespace volume stops only that agent's writes (`53100`) and never the server **[INFERENCE]**; `pukumahi deploy` takes a new base backup after creating a tablespace, and under CloudNativePG recovery fails until it does |
| Application document store | Later | A scoped per-agent store of JSON documents ([§7](#7-application-document-store-later)); not designed until an Application needs it |
| Incremental erasure scanning | Later | A pass that scans only content changed since the previous one, built only with a proven visibility protocol for transactions in flight; every pass now scans all retained content |
| Capacity numbers | M7 | The load test; §0.4 is arithmetic and defaults are proposals |
