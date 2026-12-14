# Data platform: one service, one Postgres, a database per agent

Design for the **Data layer** of a factory of agents, under the maintainer's topology decision (option A): **one data service that routes by the caller's credential, one PostgreSQL server holding a separate database per agent behind a PgBouncer pooler, with a connection allocation, a byte quota and monitoring per agent.** Backup and restore are fleet-wide; restoring one agent is a documented logical export and import. This replaces "a data service per agent" in [ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md) and the ledger; the decision is recorded in [ADR-0018](../adr/0018-one-data-platform-per-factory.md). Terms in **bold** are defined in [GLOSSARY.md](../../GLOSSARY.md); new terms are in [§0.3](#03-new-terms). Findings are cited by ID: `CX-`/`FB-` from round 1 ([ledger](../reviews/rebuttal-ledger.md)), `CX2-`/`FB2-` from round 2 ([Codex](../reviews/codex-critique-2.md), [Fable](../reviews/fable-critique-2.md)).

Nothing here is implemented. Names of tables, endpoints, commands and files are indicative. Numbers marked *proposal* are defaults to be confirmed by the capacity model and the restore drill. External facts were checked against the primary sources in [§9](#9-external-facts-relied-on); anything not checked is tagged **[INFERENCE]** and is a named test in [§8](#8-acceptance-tests-and-verification-plan).

Decisions this document relies on that are taken elsewhere are listed in [§0.2](#02-decisions-taken-elsewhere-that-this-document-relies-on); what is still open is in [§12](#12-open).

## Contents

0. [Scope, premises, capacity](#0-scope-premises-capacity)
1. [Topology](#1-topology)
2. [Resource governance](#2-resource-governance)
3. [Ingress separation](#3-ingress-separation)
4. [Identity routed by one service](#4-identity-routed-by-one-service)
5. [Backup and restore](#5-backup-and-restore)
6. [Erasure inside the platform](#6-erasure-inside-the-platform)
7. [Application document store](#7-application-document-store)
8. [Acceptance tests and verification plan](#8-acceptance-tests-and-verification-plan)
9. [External facts relied on](#9-external-facts-relied-on)
10. [Interfaces and amendments to other documents](#10-interfaces-and-amendments-to-other-documents)
11. [Findings closed](#11-findings-closed)
12. [Open](#12-open)

---

## 0. Scope, premises, capacity

### 0.1 Decisions this document implements

| Source | Decision |
|---|---|
| Topology A | One data service routing by credential; one Postgres, a database per agent, PgBouncer; allocation, quota and monitoring per agent; fleet-wide backup and restore; per-agent restore is a logical export and import |
| Ledger decision 1 | Backups: bounded pause per agent, restores to checkpoints, every Work item unfinished at the checkpoint blocked after restore, an erasure and security ledger outside the database replayed after restore |
| Ledger decisions 5, 7, 8 | Operator API with credentials the agent never holds; `ao deploy` provisions; compose identity is a per-agent secret exchanged for short-lived tokens, each recording its secret; erasure with a subject index and sweep; TLS on every connection |
| New 1 | Erasure is complete **inside the platform**: every agent's database, blobs, archived partitions, workspace files matched by the subject index and sweep. The erasure ledger stores hashed subject keys. Outcomes and artefacts carry lineage IDs, so erasure cascades to every agent that received derived content. An `erasure` event with the lineage IDs goes to registered callbacks (for example n8n). The boundary outside the platform is documented. Governed references (signed artefact links) are recommended over copies |
| New 2 | Applications get a scoped per-agent document store (JSON documents, versioned updates, under grants) instead of server-side plugins, which are dropped |
| New 3 | Capacity per agent: up to 500 Runs a day, 10k model calls a day, 4 concurrent Runs, bursts of 10 Triggers a second; up to 20 agents per platform |
| New 4 | The credential broker and the egress proxy are one platform component, the **broker**, designed in [trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker). This document places it ([§1](#1-topology)) |
| New 5 | Operator identity: individual operator principals. Service credentials (for example the orchestrator) have scoped roles and can never approve |
| New 6 | Inbound Channels: webhook-style sources run as adapters in the ingress gateway (built-ins: generic signed webhook, GitHub, Slack), with signing secrets held by the platform. Polling sources (email, RSS) run as separate connector containers next to the gateway, with credentials from the broker, and submit Triggers through an ingress credential with a trust ceiling. Further adapters are separate containers using the Trigger API, never code in the Harness. Extensions in the Harness cannot register inbound Channels; they may register outbound delivery formats only as templates the platform applies ([§3.5](#35-the-delivery-worker)) |
| New 7 | The orchestrator contract (correlation IDs, one Result each, signed webhooks, lookup, artefact links) and the operator principal model are in [orchestration-and-operators.md](orchestration-and-operators.md). This document supplies the listeners, tables and ledger records they need |

### 0.2 Decisions taken elsewhere that this document relies on

| Decision | Where it lives | Used here |
|---|---|---|
| Trust is stamped at ingress and capped by a **ceiling** per ingress credential; a Run carries an **Exposure**; gating is at sinks | [trust-and-egress.md §1, §2, §4](trust-and-egress.md#1-provenance-model) | §3.4, §4.3 |
| Trust across agents: a **Result** carries an **Attestation**, and the receiver takes the minimum with the ingress ceiling | [orchestration-and-operators.md §6](orchestration-and-operators.md#6-trust-across-agents), [trust-and-egress.md §4](trust-and-egress.md#4-trust-across-agents) | §3.4, §6.3 (lineage IDs ride in the envelope) |
| One broker is the only route of runners and MCP hosts, with a tunnel listener for Harnesses | [trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker) | §1.1, §1.3, §3.1, §4.2 |
| Roadmap: the platform core (control database, service, pooler, `ao deploy`, ledger) is needed by M1 | [§10.3](#103-roadmap-note) | |

### 0.3 New terms

| Term | Meaning |
|---|---|
| **Platform** | The shared Data layer deployment: `ingress-gateway`, `data-service`, `delivery-worker`, `pgbouncer`, `postgres`, the ledger volume, the backup target and the `broker` (the credential broker and egress proxy, [trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker)), with connector containers for polling sources. It is owned by a platform operator, not by any agent repository |
| **Control database** | `ao_control`, a database in the same Postgres. Holds the agent registry, credentials, principals, quotas, heavy-job slots, checkpoints, the lineage index. Holds no agent content |
| **Agent database** | `agent_<id>`: everything one agent persists (Sessions, Work items, journal, Memory, outbox, document store). No `agent_id` column |
| **Checkpoint** | A fleet-wide consistent point: a named WAL restore point, a workspace snapshot per agent and a blob manifest per agent, captured inside one bounded pause (§5.2) |
| **Ledger** | The append-only, hash-chained record outside the databases that survives a restore (§5.4) |
| **Recovery mode** | The fail-closed state an agent is in after a restore or import until an operator opens it (§5.6) |
| **Lineage ID** | An identifier carried by Outcomes, artefacts and Work items that records which derived content descends from which source (§6.3) |
| **Adapter** | Code in the `ingress-gateway` that authenticates one kind of webhook-style source (generic signed webhook, GitHub, Slack) from a signing secret the platform holds and turns it into a Trigger ([§3.2](#32-the-ingress-gateway)) |
| **Connector** | A container beside the gateway that polls one source (mail, feeds, Slack Socket Mode), takes its credentials from the broker and submits Triggers through the Trigger API under an ingress credential with a ceiling ([§3.4](#34-channel-ingress-and-trust-stamping)) |

### 0.4 Capacity this design is sized for (New 3)

Per agent: 500 Runs a day, 10,000 model calls a day, up to 4 concurrent Runs, bursts of 10 Triggers a second. Platform: up to 20 agents. Arithmetic, not measurement; the load test of the roadmap verifies it.

| Quantity | Arithmetic | Result |
|---|---|---|
| Domain transactions per agent | 10,000 calls × about 4 (reserve, settle, append, journal) + 500 Runs × about 20 (claim, entries, complete, outbox) | about 50,000 a day, 0.6/s average |
| Peak transactions per agent | 10 Triggers/s intake + 4 Runs × about 5/s | about 30/s |
| Peak server-connection time, all 20 agents at once | 20 × 30/s × about 5 ms | about 3 connections busy; 120 are allocated for burst and for slow statements (vector search is bounded at 800 ms, MEM-4.4) |
| Session text | 500 Runs × 50–500 KB (requirements item 2) | 25–250 MB/day/agent |
| Memory | 1–20 Facts per Run × about 6 KB per embedding | 3–60 MB/day/agent |
| Growth per agent | 30–310 MB/day | 11–113 GB a year; 20 agents: 0.2–2.3 TB a year |
| WAL archived | written bytes × a full-page-write factor of 2–3 **[INFERENCE]** | 1–15 GB/day across 20 agents |
| Ledger | accepted Triggers (at most 500–5,000 a day per agent) × about 150 bytes, plus fires, deliveries, marks | under 20 MB/day for the platform |

Defaults derived from this table (all *proposals*): pool 5 plus reserve 1 per agent; per-agent write rate 4 MiB/s; hard quota 100 GiB database plus 50 GiB blobs; a 30-day backup retention (M-5). They are configuration; the mechanisms do not depend on the values.

---

## 1. Topology

### 1.1 Components

```mermaid
flowchart LR
    subgraph Outside
        ORCH[Orchestrator: n8n, Kestra]
        OPS[Operators: ao CLI]
        WEB[Webhook senders]
        SRC[Polled sources: mail, feeds]
    end

    subgraph Agents[Per-agent compose stacks]
        H1[Harness A] --- R1[Tool-runner slots A]
        H2[Harness B] --- R2[Tool-runner slots B]
    end

    subgraph Platform
        GW[ingress-gateway<br/>adapters, no database credentials]
        CN[connectors<br/>no database credentials]
        DS[data-service<br/>agent API / operator API / internal API]
        DW[delivery-worker<br/>no database credentials]
        PB[pgbouncer<br/>transaction mode]
        PG[(postgres<br/>ao_control + agent_A + agent_B ...)]
        LG[(ledger volume)]
        BK[(backup target)]
        BRK[broker<br/>credential broker and egress proxy]
    end

    ORCH -->|intake, results| GW
    WEB --> GW
    OPS -->|operator API| DS
    GW -->|internal API, signed assertion| DS
    H1 & H2 -->|agent API, scoped token| DS
    DW -->|claim / ack| DS
    DS --> PB --> PG
    DS --> LG
    PG -->|WAL archive| BK
    DS -.->|ledger shipping| BK
    CN -->|Trigger API, ingress credential| GW
    CN -->|polling, credentials injected| BRK
    BRK -->|outbound, allowlisted| SRC
    DW -->|rendered deliveries| BRK
    BRK -->|authorise, log| DS
    H1 & H2 -->|tunnel listener: providers| BRK
    R1 & R2 -->|per-slot networks| BRK
```

| Component | Contents | Holds database credentials | Scales |
|---|---|---|---|
| `data-service` | Domain operations, token exchange, blob store, schedules, expiry sweeper, erasure and checkpoint coordinators, ledger writer. Three listeners ([§3.1](#31-three-listeners-three-networks)) | Yes: one role per agent database and one for `ao_control` | One replica until blobs are on S3 ([§1.6](#16-the-service-is-stateless-in-this-sense)) |
| `ingress-gateway` | Public and orchestrator-facing HTTP: Trigger intake, result retrieval, signed artefact links, and the **adapters** for webhook-style Channels (generic signed webhook, GitHub, Slack) with signing secrets held by the platform ([§3.2](#32-the-ingress-gateway)) | **No** | Horizontally; keeps no durable state |
| `connector` containers | One container per polling source (mail, feeds, Slack Socket Mode), beside the gateway; credentials from the broker; Triggers submitted through the Trigger API under an ingress credential with a ceiling ([§3.4](#34-channel-ingress-and-trust-stamping)) | **No** | One per source |
| `delivery-worker` | Claims outbox rows through the internal API, sends the rendered request through the broker, acknowledges ([§3.5](#35-the-delivery-worker)) | **No** | One per platform; more later |
| `pgbouncer` | Transaction-mode pool, one `[databases]` entry per agent | n/a (holds the role secrets) | One process (single-threaded), `so_reuseport` later |
| `postgres` | PostgreSQL with pgvector and `pg_trgm`; `pg_wal` on its own volume; WAL archiving | n/a | One primary; CloudNativePG later |
| Ledger volume | The ledger segments ([§5.4](#54-the-ledger)) on a volume separate from every database volume | Written by `data-service` | n/a |
| Backup target | Base backups, WAL archive, shipped ledger segments, checkpoint bundles; separate disk or an S3-compatible bucket | n/a | n/a |
| `broker` | The credential broker and egress proxy of [trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker): the only network route of tool runners, MCP hosts, the delivery worker and the connectors, and the holder of every effect credential. It authorises and logs through the internal API and has no database credentials | **No** | One process; more later |

Compose now, CloudNativePG later: a Deployment per stateless component, a `Cluster` for Postgres, a `Pooler` or a self-managed PgBouncer ([§1.5](#15-pgbouncer)), NetworkPolicies for [§1.3](#13-networks-and-who-may-reach-what).

### 1.2 Who owns the platform (R-G9, FB2-09)

The platform is **its own deployable unit**, kept in this repository under `deploy/platform/` until it is split out. A template-derived agent repository (ADR-0002) contains `agent/`, `agent.yaml`, `grants.yaml` and a compose fragment for its Harness and tool-runner slots; it **starts no Postgres and no data service**. Its compose file attaches to the platform's external networks, and `ao deploy` registers the agent with the platform ([§1.4](#14-provisioning-by-ao-deploy)). One platform operator owns the server's upgrades, extensions, backups, quotas and alerts; the ownership table is [§2.7](#27-alerts-and-who-owns-them). A pgvector or major-version upgrade is one event for the platform, announced by `ao deploy --plan` against every registered agent (operations R-G8).

### 1.3 Networks and who may reach what

| Network | Members | Purpose |
|---|---|---|
| `ao-ingress` | `ingress-gateway` (its published port), the connectors, orchestrator, webhook senders | The only network with a published host port |
| `harness-net-<agent>` | that agent's Harness, `data-service` (agent listener), `broker` (tunnel listener) | Runtime to data layer and, under the default route profile `broker_tunnel`, to its providers through the broker. One per agent and `internal`, so Harnesses share no segment. Harnesses open **no inbound port** ([§3.3](#33-inbound-channels-leave-the-harness)) |
| `egress-<agent>-<name>` | one tool-runner slot or MCP host of that agent, and the `broker` | The only route of a runner ([execution.md §1.8](execution.md#18-egress-route-and-mcp-hosts-maintainer-decision-2)). One per slot, `internal` |
| `ao-operator` | `data-service` (operator listener) and operator tooling | Bound to the host loopback or a VPN interface, never published to the world |
| `ao-internal` | `data-service` (internal listener), `ingress-gateway`, `delivery-worker`, `broker` | Platform components calling the data service. No agent, no orchestrator |
| `ao-data` | `data-service`, `pgbouncer`, `postgres`, the `ao-provision` job, the backup jobs | Database access. No Harness, no gateway, no worker, no broker |
| `ao-brokered` | `delivery-worker`, the connectors, the `broker` (platform-facing listener) | The only route out of the delivery worker and the connectors: through the broker, which applies the agent's destination allowlist |
| `ao-egress` | the `broker` only | The broker's route to the Internet. No other container is attached; `data-service` and `postgres` are **never** on it |
| `ao-backup` | the backup jobs, `postgres` (WAL archive), the ledger shipper, the backup target | Backup traffic only |

Invariants: (1) `data-service` has no route to the internet (it never calls a model, TD-17); (2) the only host-published port is the gateway's, plus the operator listener on loopback; (3) no component on `ao-ingress` can reach `ao-data` or `ao-operator`; (4) Harnesses can reach `data-service` and, through the broker's tunnel listener, the providers they are configured for, and nothing in `ao-data` or of another agent; (5) the `broker` is the only container with a route to the Internet, and tool runners, MCP hosts, the delivery worker and the connectors reach the outside only through it. In Docker Compose, members of one network can connect to each other's open ports; Harness networks are per agent and Harnesses listen on nothing, so there is no lateral path. Kubernetes uses a NetworkPolicy per agent on top ([ADR-0018](../adr/0018-one-data-platform-per-factory.md)).

### 1.4 Provisioning by `ao deploy`

`ao deploy` (operations §8.1) runs the platform steps as a one-shot container `ao-provision` on `ao-data`, holding the bootstrap admin credential `ao_admin` only for the run (a Docker secret mounted into that container alone). The data service never holds `CREATEDB`, `CREATEROLE`, DDL rights or superuser rights (TD-10, FB-21).

Per agent `A` (idempotent, each step recorded in `ao_control.agents.provision_state`):

1. **Roles.** `agent_A_owner` (DDL; used by the migration job over a direct connection, never by the data service), `agent_A` (runtime role, `LOGIN`, data rights only, no DDL, no `CREATE`), `agent_A_ro` (optional, read-only operator tooling). Passwords are 256-bit random, stored as SCRAM secrets.
2. **Database.** `CREATE DATABASE agent_A OWNER agent_A_owner CONNECTION LIMIT n` (optionally `TABLESPACE`, [§2.4](#24-byte-quotas-what-postgres-can-and-cannot-enforce)); then `REVOKE ALL ON DATABASE agent_A FROM PUBLIC` and `GRANT CONNECT` to `agent_A`, `agent_A_owner` and, if any, `agent_A_ro` only. Extensions (`vector`, `pg_trgm`) are created by `ao_admin`.
3. **Role defaults.** `ALTER ROLE agent_A SET statement_timeout`, `idle_in_transaction_session_timeout`, `lock_timeout`, `search_path`, `temp_file_limit`. These are applied when a server connection logs in; every server connection of that pool is the same role, so they are uniform under pooling ([ALTER ROLE](https://www.postgresql.org/docs/18/sql-alterrole.html)).
4. **Migrations.** `ao-data migrate` as `agent_A_owner`, direct connection, one database (operations §2). After a migration that changes a result type, `ao deploy` issues `RECONNECT` on the PgBouncer console for that database ([§1.5](#15-pgbouncer)).
5. **Platform meta.** A singleton `platform_meta(agent_id, db_uuid)` in the agent database; the same pair in `ao_control.agents`. Used by the routing assertion ([§4.5](#45-routing-never-crosses-databases-how-it-is-enforced)).
6. **Registry and pooler.** A row in `ao_control.agents` (`db_name`, `db_uuid`, `pool_size`, `reserve_pool`, quotas, `grants_version`, `state='active'`). `ao deploy` renders `pgbouncer.ini` and `userlist.txt` from the registry and sends `RELOAD`.
7. **Credentials and grants.** Issues the runtime credential ([§4.2](#42-principals-and-credentials)), loads the operator-owned `grants.yaml` into `agent_grants` (versioned) together with the agent's ingress credentials, adapter registrations, callbacks and relays ([orchestration-and-operators.md §8.3](orchestration-and-operators.md#83-grantsyaml)), and loads the egress config for the broker ([trust-and-egress.md §2.3](trust-and-egress.md#23-the-allowlist-format)). The runtime cannot write any of them.
8. **Schedules and Objectives.** Registered from `agent.yaml` and Extension exports (FB-25).
9. **Routing smoke test.** As `agent_A`, connect through PgBouncer to `agent_A` (must succeed) and to every other registered database (must fail); abort provisioning on any other result.

**Retiring an agent** (`ao agent retire`): revoke its credentials, freeze it, take a final export bundle ([§5.8](#58-restoring-one-agent-logical-export-and-import)), remove its `[databases]` entry, and drop the database only after the bundle's retention (30 days) unless an operator forces it. Retirement writes S-records to the ledger and counts as an erasure source for the agent's data ([§6](#6-erasure-inside-the-platform)).

### 1.5 PgBouncer

**Mode: transaction pooling.** A server connection is held only for a transaction, so a few dozen server connections serve many clients ([features](https://www.pgbouncer.org/features.html)). Settings (*proposals* in brackets):

| Setting | Value | Why |
|---|---|---|
| `pool_mode` | `transaction` | Connection economy; the data service never holds a transaction across the network (ADR-0014) |
| `[databases]` per agent | `agent_A = host=postgres.ao.internal dbname=agent_A pool_size=5 reserve_pool_size=1 max_db_connections=6 max_db_client_connections=20` | The per-agent allocation ([§2.1](#21-connection-allocation)). No `user=`: the pool user is the client's role, so a client of role `agent_A` can never reach another database's role |
| `auth_type` | `scram-sha-256` with `auth_file` | SCRAM secrets in the file must match PostgreSQL's (same salt and iterations) when the database entry has no forced user ([auth file limitations](https://www.pgbouncer.org/config.html#authentication-file-format)). `ao deploy` generates the secret once and writes it to both |
| `auth_type = hba` with `sameuser` (hardening) | Role name equals database name | Rejects a client of role `agent_A` asking for `agent_B` at the pooler as well as at Postgres. PgBouncer's HBA supports `sameuser` in the database field. **[INFERENCE]**: tested in P3 |
| `query_wait_timeout` | 5 s | A client queued longer is disconnected; the service answers `503 db_busy` with `Retry-After` and counts it |
| `transaction_timeout` | 60 s | A client that holds a transaction longer than any domain operation should is disconnected |
| `max_prepared_statements` | 200 (default) | Protocol-level prepared statements ([below](#transaction-mode-rules-the-service-must-obey)) |
| `server_tls_sslmode` | `verify-full`, with `server_tls_ca_file` | Decision 8: TLS on every connection; `client_tls_sslmode = require` with the deployment CA's leaf (operations §3.2) |
| `max_client_conn` | 500 | 20 agents × 20 client connections, with headroom for the control pool and direct tools |
| Version | **1.26.1 or later** | 1.26.0 and earlier carry an authentication bypass (CVE-2026-107350) and unauthenticated denial-of-service bugs ([release notes](https://www.pgbouncer.org/2026/10/pgbouncer-1-26-1)) |

PgBouncer is single-threaded and one instance is a single point of failure, like the single Postgres primary in compose. A restart drops client connections; the data service retries idempotent operations under TD-7. `so_reuseport` runs several instances if CPU ever matters ([config](https://www.pgbouncer.org/config.html#so_reuseport)); at 20 × 30 transactions a second it should not.

**CloudNativePG mapping (later).** The operator's `Pooler` resource sets only the `*` fallback database in PgBouncer, so per-database pool sizes are not configurable through it ([CNPG pooling](https://cloudnative-pg.io/docs/1.31/connection_pooling/)). Two ways to keep the allocation: one `Pooler` per agent with `default_pool_size` and `max_db_connections` set to that agent's allocation, or a self-managed PgBouncer Deployment with explicit `[databases]` entries. Either keeps [§2.1](#21-connection-allocation). Which one is chosen when Kubernetes lands is **[INFERENCE]** (not tested here).

#### Transaction-mode rules the service must obey

The feature table says which session features break ([features](https://www.pgbouncer.org/features.html)). The data service's rules, each a lint or a test ([§8](#8-acceptance-tests-and-verification-plan)):

| # | Rule | Reason and consequence |
|---|---|---|
| T1 | Settings only with `SET LOCAL` or `set_config(name, value, true)`. A plain `SET`, `RESET` or `DISCARD` is forbidden in service code | `SET`/`RESET` are "Never" under transaction pooling and would leak to the next client of that server connection. `SET LOCAL` lasts to the end of the transaction ([SET](https://www.postgresql.org/docs/18/sql-set.html)), which is exactly the pooling boundary. Memory's `SET LOCAL hnsw.*` and `statement_timeout` (MEM-4.3) comply |
| T2 | **No `LISTEN`.** `NOTIFY` is not used either | `LISTEN` is "Never". Also, notifications go through one queue; when it is full `NOTIFY` transactions fail at commit, and a session that listens and then holds a transaction open blocks cleanup ([NOTIFY](https://www.postgresql.org/docs/18/sql-notify.html)). With 20 databases that queue would couple them. **TD-6's `GET /v1/work/stream` therefore wakes a waiting claim in process and polls the database every 1 s (jittered, backing off to 5 s when idle).** Correctness never depended on the wake-up, and a claim is not on the sub-10 ms intake path |
| T3 | Advisory locks only transaction-level (`pg_advisory_xact_lock`) | Session-level advisory locks are "Never" ([locks](https://www.postgresql.org/docs/18/explicit-locking.html)). The migration runner (TD-4) and every backup or export job connect **directly**, not through PgBouncer. Advisory locks are per database (`pg_locks.database`, [view](https://www.postgresql.org/docs/18/view-pg-locks.html)), so the 20 migration locks do not collide. Cluster-wide serialisation uses leased slot rows ([§2.5](#25-maintenance-and-heavy-jobs)), not advisory locks |
| T4 | Prepared statements: **off by default** (`prepare_threshold=None` on every connection). May be switched on once the startup capability check passes: PgBouncer 1.22 or later, `max_prepared_statements > 0`, client libpq 17 or later (or `prepared_max=None`) | psycopg supports PgBouncer's tracking from 3.2 under exactly these conditions ([psycopg](https://www.psycopg.org/psycopg3/docs/advanced/prepare.html)). Enabling is a measured optimisation, not a dependency |
| T5 | No SQL-level `PREPARE`/`EXECUTE`/`DEALLOCATE`, no `WITH HOLD` cursors, no `LOAD`, no temp tables that keep rows across transactions | "Never" under transaction pooling |
| T6 | After DDL that changes a result type, `RECONNECT` on the admin console | Otherwise `cached plan must not change result type` ([config](https://www.pgbouncer.org/config.html#max_prepared_statements)). `ao deploy` does it |
| T7 | `search_path` and timeouts are role-level defaults (§1.4 step 3), not per-connection `SET` | `search_path` tracking by PgBouncer needs PostgreSQL 18 and is a safety net, not the mechanism |

### 1.6 The service is stateless, in this sense

"Stateless" means: no durable state lives in the process, so a restart loses nothing and replicas can be added. What stays in memory is a cache: verification keys, the agent registry, the credential table, per-agent client pools and rate-limit counters.

| Requirement before a second `data-service` replica | Where it is met |
|---|---|
| Blobs on S3-compatible storage, one prefix per agent, no local blob volume | Operations/roadmap: "S3-compatible later" (TD-14) |
| JWT signing keys shared: stored in the control database encrypted with a key delivered as a Docker secret (`ao_signing_kek`), not in memory (operations §2.6) | §4.3 |
| Revocation seen by all replicas: each replica polls `agents.revocation_generation` and `agent_credentials` every 2 s (`revocation_poll`); operator, token-exchange and erasure operations read the database directly | §4.3. This replaces the `LISTEN/NOTIFY` invalidation operations §3.6 sketched (T2) |
| Schedules, expiry sweeps, maintenance and erasure jobs claimed with `SKIP LOCKED` on leased rows, unique `(schedule_id, fire_time)` (FB-25); no leader election | Already the design |
| Rate-limit counters: per replica, so the effective limit is `replicas ×` the setting. Divide the configured limit by the replica count, or move counters to the database | §2.2 |
| Ledger writer: one writer per segment, so either one replica owns the ledger or segments are per replica with a merged sequence | **Open** ([§12](#12-open)); until resolved the service runs with `replicas: 1` |

Until the last row is resolved, the supported shape is one replica. The gateway scales independently from the start because it holds nothing.

---

## 2. Resource governance

Separate databases separate access, not CPU, I/O, WAL, connection slots or disk ([CX2-05](../reviews/codex-critique-2.md), [FB2-09](../reviews/fable-critique-2.md)). This section keeps cluster-wide governance (operations R-G1 to R-G6, R-G8, R-G9).

### 2.1 Connection allocation

Server connections, with the proposals of [§0.4](#04-capacity-this-design-is-sized-for-new-3):

| Consumer | Allocation | Count for 20 agents |
|---|---|---|
| Agent pools (through PgBouncer) | `pool_size 5 + reserve_pool_size 1` per agent (4 concurrent Runs plus intake or maintenance, plus one for a slow statement) | 120 |
| Control database pool | 4 (through PgBouncer) | 4 |
| Direct connections | migrations 1, `pg_dump -j 4` export 5, backup and base-backup streams 2, monitoring 2, operator tools 5, provisioning 1 | 16 |
| `superuser_reserved_connections` | 3 | 3 |
| `reserved_connections` | 5, for roles with `pg_use_reserved_connections` (the monitoring and operator roles) | 5 |
| **`max_connections`** | the sum, rounded up | **160** (default is 100, [connection settings](https://www.postgresql.org/docs/18/runtime-config-connection.html)) |

Three layers enforce a per-agent limit, each independently:

1. **Client side:** the agent's `AgentContext` owns a psycopg pool with `max_size = pool_size + reserve_pool` and an in-flight semaphore (`agent_inflight_max`, proposal 24). A request over the semaphore gets `429 agent_busy`.
2. **PgBouncer:** `pool_size`, `reserve_pool_size`, `max_db_connections` and `max_db_client_connections` per database. A waiting client beyond `query_wait_timeout` is dropped.
3. **PostgreSQL:** `CONNECTION LIMIT` on the role and the database (pool + reserve + the direct slots that role may use). It is **only approximately enforced** and is not applied to superusers or background workers ([CREATE DATABASE](https://www.postgresql.org/docs/18/sql-createdatabase.html)); it is a backstop, not the allocation.

`ao deploy --plan` computes the table above from the registry, prints it, and **refuses** to register an agent whose allocation would push the sum over `max_connections` minus the reserved slots. Admission of agent number 21 is therefore a visible decision (raise `max_connections` and memory, or shrink pools), not a runtime surprise. Each connection costs memory in the server; `work_mem` is set per role so that `max_connections × work_mem × a small factor` stays below the memory limit ([resource settings](https://www.postgresql.org/docs/18/runtime-config-resource.html) explain that concurrent operations multiply it).

### 2.2 Aggregate admission

| Limit | Scope | Value (*proposal*) | Over the limit |
|---|---|---|---|
| In-flight requests | per agent | 24 | `429 agent_busy` |
| In-flight database-bound requests | platform | 96 | `503 platform_busy`, `Retry-After` |
| Trigger intake | per agent | bursts of 10/s (a token bucket of 10 per credential, refilled at 2/s, in front of the agent-wide queue cap, [orchestration-and-operators.md §2.6](orchestration-and-operators.md#26-backpressure-and-limits)); per source 50% of `Q_cap` (execution §4.4) | `429` (Intake rules) |
| Write bytes | per agent | 4 MiB/s, burst 16 MiB; platform 32 MiB/s | `503 write_rate`, `Retry-After`; bounds WAL generation per agent |
| Upload bytes | per agent | counted in the write rate and the blob quota | `413`/`503` |
| Heavy jobs | platform | [§2.5](#25-maintenance-and-heavy-jobs) | job waits for a slot |
| Control-plane calls (operator, ledger, acks) | platform | exempt from the admission cutoffs of §2.3 | Served last to be shed |

A noisy agent exhausts its own allocation first. Counters are per replica ([§1.6](#16-the-service-is-stateless-in-this-sense)).

### 2.3 WAL and disk headroom

If the file system holding `pg_wal` fills, PostgreSQL panics and shuts down: no committed transaction is lost, but every agent is offline until space is freed. WAL accumulates while archiving fails ([continuous archiving](https://www.postgresql.org/docs/18/continuous-archiving.html)). Therefore:

| Control | Design |
|---|---|
| Layout | `pg_wal` on its own volume (symlink or CNPG `walStorage`, [storage](https://cloudnative-pg.io/docs/1.31/storage/)), separate from the data volume, the ledger volume and the backup target |
| Settings | `archive_mode = on`, `archive_timeout = 60s` ([bounded data loss](https://www.postgresql.org/docs/18/runtime-config-wal.html#GUC-ARCHIVE-TIMEOUT)), `max_wal_size` raised above the default 1 GB to about 8 GB, `max_slot_wal_keep_size` set (default `-1` means a replication slot may retain unlimited WAL, [replication settings](https://www.postgresql.org/docs/18/runtime-config-replication.html)) |
| Measurements | `ao_pg_wal_bytes` (`pg_ls_waldir()`), `ao_pg_wal_free_ratio`, `pg_stat_archiver` (`failed_count`, `last_failed_time`, last archived age), replication slot `wal_status`, `ao_pg_data_free_ratio`, runway = free bytes ÷ 10-minute WAL rate |
| Admission cutoffs on the *free ratio of `pg_wal`, the data volume and the backup target*, whichever is lowest | **Stage 1 (below 25%)**: reject ingest-heavy writes (`503 platform_degraded`): Trigger intake, blob uploads, Memory backfill, index builds, exports. **Stage 2 (below 15%)**: also stop claiming new Runs; running Runs finish or park. **Stage 3 (below 8%)**: control operations only (operator API, ledger, acks, backup coordinator) |
| Archive outage | Stage cutoffs act on free space, not on rates. Under sustained *maximal* load across 20 agents the runway is minutes; under the sized load (1–15 GB/day) it is days. The alert is on the runway, so the operator sees "archive failing, 36 h of runway" long before stage 1 |

### 2.4 Byte quotas: what Postgres can and cannot enforce

**What PostgreSQL can enforce.** Nothing per database or per role. The `CREATE DATABASE` and `CREATE TABLESPACE` synopses contain no size option ([CREATE DATABASE](https://www.postgresql.org/docs/18/sql-createdatabase.html), [CREATE TABLESPACE](https://www.postgresql.org/docs/18/sql-createtablespace.html)); `temp_file_limit` bounds temporary files per process ([resource settings](https://www.postgresql.org/docs/18/runtime-config-resource.html)). A tablespace is a directory, and capacity belongs to the file system under it.

**What a per-agent tablespace buys, and costs.** A database's tablespace holds its system catalogs, its objects by default and its temporary files ([tablespaces](https://www.postgresql.org/docs/18/manage-ag-tablespaces.html)). With one tablespace per agent on its own bounded file system, a full volume stops **only that agent's writes** (an `ERROR`, SQLSTATE `53100`), never the server **[INFERENCE: P11]**. `pg_wal` and shared catalogs are not in it. Costs: tablespaces are cluster-wide objects that "cannot be treated as an autonomous collection of data files", cannot be backed up individually, and `CREATE TABLESPACE` is WAL-logged with the absolute path ([tablespaces](https://www.postgresql.org/docs/18/manage-ag-tablespaces.html), [caveats](https://www.postgresql.org/docs/18/continuous-archiving.html)). Under CloudNativePG, adding or removing a tablespace makes recovery from WAL fail until a new base backup is taken ([CNPG tablespaces](https://cloudnative-pg.io/docs/1.31/tablespaces/)).

**Decision.** Two profiles, both with service-enforced quotas:

| Profile | When | Enforcement |
|---|---|---|
| **`service-quota` (default, compose)** | No bounded file systems available | The data service measures and enforces. A hard filesystem limit does not exist on the Docker `local` volume driver (execution §2.6 says the same of workspaces); this is stated, not claimed as hard |
| **`tablespace-quota` (hardening)** | Each agent's tablespace is on a bounded file system (a PVC in Kubernetes, an XFS project quota, a bounded loop-mounted file system) | The service quota below, plus the physical limit as a backstop. `ao deploy` takes a new base backup and a checkpoint after creating a tablespace |

**The service quota.** Per agent, in `ao_control.agents`: `db_bytes_hard` (100 GiB), `blob_bytes_hard` (50 GiB), `doc_bytes_hard` (counted inside `db_bytes_hard`), soft at 80%.

| Measurement | How, every `quota_interval` (60 s) |
|---|---|
| Database bytes | `pg_database_size('agent_A')` (needs `CONNECT` or `pg_read_all_stats`, [size functions](https://www.postgresql.org/docs/18/functions-admin.html)); a per-table breakdown (`pg_total_relation_size` on the largest relations) every 15 minutes |
| Blob bytes | Counters kept by the blob store, per agent prefix |
| Workspace bytes | Reported by the runner's supervisor (soft quota, execution §2.6); not a Postgres quantity |

| State | Behaviour |
|---|---|
| `ok` | None |
| `warn` (above soft) | Alert `ao_quota_state{agent}` = 1 and a `/status` line |
| `hard` (above hard) | Rejected with `507 quota_exceeded` or `503`: new Trigger intake, new Run claims, blob uploads, Memory writes that grow, document writes that grow. **Allowed** for `quota_grace` (10% above hard): the in-flight Runs' own writes (entries, journal, settlement) so they can finish or park. Beyond grace the Run stops with reason `quota_exhausted` and becomes `resumable`; nothing is lost |
| Recovery | An operator frees space (`ao delete`, archive, raise quota) and the state returns to `ok` at the next measurement |

**Overshoot is bounded.** The most an agent can write between two measurements is `write_rate × (quota_interval + admission delay)` = 4 MiB/s × 65 s ≈ 260 MiB. Admission therefore requires `Σ hard quotas × 1.0 + 20 agents × 260 MiB ≤ 0.7 × data volume`; `ao deploy --plan` prints it and refuses otherwise unless `quota.oversubscribe: true`, which turns the free-space alerts of §2.3 into the real protection. For 20 agents at 150 GiB that is a data volume of about 4.3 TB. Bloat from dead tuples counts in `pg_database_size`, so the quota sees it; autovacuum is cluster-wide and not tunable per database (see §2.5).

### 2.5 Maintenance and heavy jobs

Postgres has no per-database CPU or I/O budget. The platform schedules the heavy work itself.

**Slot table.** `ao_control.heavy_slots(kind, capacity)` and `heavy_leases(kind, agent_id, owner_incarnation, taken_at)`. A job takes a lease with `SKIP LOCKED`; a lease belongs to an incarnation and is released on completion or when the owning service restarts. (Advisory locks cannot do this: [T3](#transaction-mode-rules-the-service-must-obey).)

| Kind | Capacity (*proposal*) | Jobs (Memory MEM-11.4 and others) |
|---|---|---|
| `index_build` | 1 | HNSW and other `CREATE INDEX CONCURRENTLY`, REINDEX |
| `migration` | 1 | `ao-data migrate`, online steps |
| `rebuild` | 2 | Embedding backfill, `stats-fold` backlog, statistics reconciliation, `memory rebuild` |
| `archive` | 2 | Partition archive, thaw, archive rewrite for erasure |
| `purge` | 2 | Deletion purge, blob GC |
| `export_import` | 1 | Logical export, import, `pg_restore` post-data |
| `backup` | 1 | Base backup, checkpoint coordinator (own priority, see §5) |

- **Windows.** Each kind may have a UTC window (`maintenance_windows`); `index_build` and `export_import` default to the platform's quiet hours.
- **Memory.** `maintenance_work_mem` is set with `SET LOCAL` inside the build transaction by the leasing job, within a platform budget `maint_mem_budget` shared by the leases ([maintenance_work_mem](https://www.postgresql.org/docs/18/runtime-config-resource.html)).
- **Parallelism.** `max_parallel_maintenance_workers` and `max_parallel_workers_per_gather` are set per role (`ALTER ROLE … SET`); `autovacuum_max_workers` is cluster-wide and not per database, so a vacuum backlog in one agent is visible (`pg_stat_progress_vacuum`, dead-tuple ratio per agent) and alerted, not isolated.
- **Statement discipline.** `statement_timeout`, `lock_timeout`, `idle_in_transaction_session_timeout` are role defaults; maintenance statements override with `SET LOCAL`.

### 2.6 Why one agent cannot take the others down (and what remains)

| Shared resource | Per-agent control | Remaining shared risk |
|---|---|---|
| Connections | §2.1, three layers | A burst across all agents at once: bounded by the sum |
| Disk (data) | §2.4 quotas, headroom | Autovacuum bloat between measurements; bounded by the overshoot formula |
| `pg_wal` | Write-rate limits, §2.3 cutoffs, runway alert | Sustained maximal load plus an archive outage: minutes of runway. This is a platform-level alert, not an agent limit |
| CPU and I/O | Statement timeouts, parallel-worker limits, heavy slots | Postgres cannot throttle per database; a pathological query is bounded by its timeout |
| Memory | `work_mem` per role, `maint_mem_budget` | The sum of connections |
| Extension and major upgrades | `ao deploy --plan` checks every agent first (R-G8) | One upgrade event for all agents |
| `pg_notify` queue | Not used (T2) | None |

### 2.7 Alerts and who owns them

The platform operator owns every row. Rules go in the alert-rule file `ao deploy` renders (operations §6.4); thresholds are *proposals*.

| Alert | Condition | Severity |
|---|---|---|
| `ao_archive_failing` | `pg_stat_archiver.failed_count` rising, or last archive older than 5 minutes | critical |
| `ao_wal_runway_low` | runway < 24 h (warning), < 6 h (critical) | warning/critical |
| `ao_pg_free_ratio_low` | any of the three volumes < 25% / 15% / 8% | warning/critical/page |
| `ao_connections_near_limit` | `pg_stat_activity` count > 85% of `max_connections`, or PgBouncer `cl_waiting` > 0 for 1 minute | warning |
| `ao_agent_pool_saturated{agent}` | pool wait time > 1 s over 5 minutes | warning |
| `ao_quota_state{agent}` | 1 (warn), 2 (hard) | warning/critical |
| `ao_heavy_slot_wait{kind}` | wait > 30 minutes | warning |
| `ao_checkpoint_stale` | no successful checkpoint for 2 × cadence | critical |
| `ao_checkpoint_pause_seconds` | p95 > 60 s | warning |
| `ao_ledger_ship_lag` | oldest unshipped ledger segment > 5 minutes | critical |
| `ao_routing_violation` | any increment | **page** |
| `ao_recovery_mode{agent}` | an agent in recovery mode longer than 24 h | warning |
| `ao_pgbouncer_version` | below 1.26.1 | critical |
| `ao_vacuum_backlog{agent}` | dead-tuple ratio > 30% for 24 h | warning |

---

## 3. Ingress separation

Closes FB2-06: the service holding database credentials and the operator API must not be the bare public webhook surface; inbound Channels need authenticated ingress and the Harness needs none; the outbox needs a named deliverer.

### 3.1 Three listeners, three networks

`data-service` exposes three listeners from one image, each on its own port, network and token audience. A token for one audience is rejected by the others. [orchestration-and-operators.md §1.3](orchestration-and-operators.md#13-listeners-per-audience-fb2-06) names the same audiences `runtime`, `operator` and `ingress`; its `ingress` listener is the gateway below plus the internal API.

| Listener | Network | Audience | Callers | Operations |
|---|---|---|---|---|
| **agent API** | `harness-net-<agent>` | `ao-data` | The Harness of one agent (runtime credential) | Every domain operation of TD-5, the document store, incarnation registration, token exchange |
| **operator API** | `ao-operator` | `ao-operator` | Individual operator principals (the `ao` CLI) and `relay` credentials | Approve, answer, promote, declassify, delete, erase, unblock, retry, backup, restore, export, import, recovery open, quotas, credentials, egress config |
| **internal API** | `ao-internal` | `ao-internal` | `ingress-gateway`, `delivery-worker`, `broker` | Intake from the gateway, outbox claim (rendered) and ack, result and artefact reads for the gateway, the broker's authorise, log and binding calls ([trust-and-egress.md §5.6](trust-and-egress.md#56-request-lifecycle)) |

The agent API and operator API run in one process because both need database credentials; they are separated by listener, network, audience and authority checks, and are separable by flag (`--listen`) should a hardware boundary be wanted. The **gateway** is where the process split matters: it faces the world and has no database credentials.

### 3.2 The `ingress-gateway`

The minimal safe arrangement. It terminates TLS for the public hostnames (operator-supplied certificate; the local deployment CA is for internal hops only, operations §3.2) and does only this:

1. **Authenticates the caller** against an **ingress credential**: a `service` credential bound to one agent ([orchestration-and-operators.md §1.2](orchestration-and-operators.md#12-credential-kinds)), or an **adapter registration** ([§3.4](#34-channel-ingress-and-trust-stamping)) whose signing secret the platform holds. Verifiers (hashed bearer secrets, signing secrets, public keys) reach the gateway as a periodically refreshed read-only snapshot from the internal API; the gateway holds no database credential.
2. **Applies cheap limits before anything else:** body size (`max_trigger_bytes`, proposal 256 KiB), per-credential and per-IP rate, content type, replay window for signed webhooks, JSON depth.
3. **Runs the adapter** for a webhook-style source: it verifies the vendor's documented signature scheme from the platform-held signing secret and the replay window, and maps the payload into Trigger parts. Built-in adapters: a generic signed webhook (an HMAC over the raw body, with header names and replay window declared as data), GitHub and Slack. Any further adapter is a separate container that calls the Trigger API as an ordinary ingress credential: never code in the Harness, and never code added to the gateway at run time.
4. **Forwards** the verified request over HTTPS (deployment CA, server-authenticated) on `ao-internal` with a **gateway assertion**: a JWT signed by the gateway's own key (audience `ao-internal`, 30 s lifetime) carrying `ingress_credential_id`, `channel_id`, the SHA-256 of the body, a nonce and the gateway instance ID.
5. **Serves** read endpoints for orchestrators (terminal results, artefact links) by calling the internal API, holding nothing.

The data service treats the assertion as proof of **identity only**: it looks up the credential's **ceiling** (trust ceiling, allowed agents, allowed channel) in its own registry and stamps the Work item. A compromised gateway can therefore impersonate any *ingress* credential (it is inside the trusted computing base for intake) but cannot exceed any ceiling, reach the operator or agent API, mint approvals, or touch a database. It never sees the agent's runtime credential or an operator token.

### 3.3 Inbound Channels leave the Harness

The built-in HTTP Channel and every other inbound Channel move out of the Harness. In the platform topology the Harness opens **no inbound port** and has no Channel adapter:

- **Inbound** Trigger intake, status and Human-request answers arrive at the gateway (webhook-style adapters and Trigger intake, [§3.4](#34-channel-ingress-and-trust-stamping)) or at the operator API (answers).
- **Streamed output and status** come from the data service read API (Session and Run events) through the gateway, under the caller's grants; this is also what the `reference` telemetry profile needs (`ao inspect`).
- **Outbound** Channel deliveries go through the outbox and the `delivery-worker` ([§3.5](#35-the-delivery-worker)).
- **Extensions.** An Extension in the Harness cannot register an inbound Channel. It may ship an outbound delivery template (data, [§3.5](#35-the-delivery-worker)), never a delivery path.

### 3.4 Channel ingress and trust stamping

Trust is stamped by the data service from the authenticated credential, never from the request, and the ceiling can only lower ([trust-and-egress.md §4.3](trust-and-egress.md#43-intake-stamping-and-the-minimum-rule)):

| Channel kind | Runs where | How a Trigger is authenticated | Ceiling stamped by the data service |
|---|---|---|---|
| **Webhook-style source** (generic signed webhook, GitHub, Slack) | An **adapter** in the gateway | The platform-held signing secret of the adapter registration, a data record in `grants.yaml` (adapter kind, secret reference, replay window, agent, source) | The ceiling configured for that registration (default `external`) |
| **Polling source** (mail, RSS, Slack Socket Mode) | A **connector** container beside the gateway; its source credentials come from the broker | Its ingress credential (kind `service`) | The ceiling of that credential: `external` by default; raising it is an explicit operator choice in `grants.yaml` |
| **Orchestrator** (`service` credential) | Gateway | Its credential; the body carries `declared_trust` (can only lower the ceiling), attestations and `lineage_ids` ([§6.3](#63-lineage-ids)) | `trust_ingress` by [orchestration-and-operators.md §6.2](orchestration-and-operators.md#62-the-rule): the minimum of the credential's ceiling, the declared trust and every attestation. A downstream agent never gets more trust than the ceiling configured for the orchestrator credential, which defaults to `external` |
| **Relay** (chat app) | Operator API and gateway | Its relay credential plus an asserted end-user identity | The sender cap of orchestration §6.2 |
| **Operator** (`ao trigger send`) | Operator API | An operator token | `operator` |

Work submitted from the runtime (follow-ups, schedule firings) is capped at the trust of the Run it originates from (FB-02 condition); the Harness cannot raise it.

**Envelope.** Every Trigger carries the immutable ingress envelope of [orchestration-and-operators.md §2.3](orchestration-and-operators.md#23-trust-stamping) and memory.md MEM-7.1, with `{ingress_credential_id, channel_id, source_id, operation_id, correlation_id, lineage_ids, declared_trust, received_at}` among its fields. The data service records it on the Work item; Memory takes `trust_ceiling` from it (MEM-7.1). `operation_id` is the stable logical identity across retries and **restores** ([§5.5](#55-recovery-ledger-receipts)): the correlation ID when the Trigger has one, otherwise the identity of its dedup key.

### 3.5 The delivery worker

A named component, `delivery-worker`, owns outbound delivery (Results, relay notifications, alerts, digests, erasure callbacks):

- It claims outbox rows through the internal API (`POST /v1/deliveries/claim`, a leased claim with `SKIP LOCKED`), sends, and acknowledges (`POST /v1/deliveries/{id}/ack`). **The data service renders each claim at claim time**: a machine delivery from the stored Result, so redaction and erasure take effect on a replay ([orchestration-and-operators.md §3.5, §3.7](orchestration-and-operators.md#35-data-model-and-the-terminal-transaction)); a human notification from the structured payload the Harness wrote in the Run's terminal transaction and the declared template for its format. The claim response is the final request to send, so the worker holds no template engine, no Channel code and no database credentials.
- **Templates.** A delivery format is data: a named template per Channel kind, declared by the operator or shipped by an Extension and loaded by `ao deploy` into the registry after review in `--plan`. It substitutes declared fields into JSON or text with the platform's escaping, contains no code and cannot add recipients, URLs or credentials.
- Recipients and callbacks are registered at deploy in `grants.yaml` ([orchestration-and-operators.md §4.1, §8.3](orchestration-and-operators.md#41-callbacks)), each backed by a destination entry in the egress config ([trust-and-egress.md §2.7](trust-and-egress.md#27-channel-deliveries-and-outcome-reports)). The worker signs deliveries with the callback's signing secret, a message-authentication key and not an effect credential; a header credential a receiver requires is a broker record. The worker has no agent API access and no route to `ao-data`.
- Outbound traffic leaves through the broker (`ao-brokered`).
- Delivery is at least once. Every request carries the `delivery_id` and the correlation ID; receivers deduplicate on them (outbox pattern; the receiver must be idempotent). A terminal Result is also retrievable through the gateway (`GET /v1/results/{correlation_id}`, [orchestration-and-operators.md §4.6](orchestration-and-operators.md#46-replay-lookup-and-reconciliation)), so a lost callback is recoverable (CX2-06).
- A `failed` Result or an expired Human request is delivered even if the Harness is down, because the worker reads the outbox, not the Harness.
- **Ledger.** The data service writes a `delivery` receipt to the ledger before returning the claim and an `acked` receipt before committing the ack ([§5.4](#54-the-ledger)).

### 3.6 What the three listeners and the gateway give

| Scenario (FB2-06) | Outcome |
|---|---|
| 50 attacker-shaped requests a second on the public listener | They reach only the gateway, which has no database credentials and applies limits first. A missing route guard there exposes intake, not the operator API or a database |
| An inbound Channel's Trigger | Stamped at the ceiling of its adapter registration or connector credential (default `external`), never from the Harness |
| A compromised connector | It holds its source credentials only through the broker and an ingress credential with a ceiling; it cannot reach the operator or agent API or a database |
| `failed` Results and expiry alerts when a Harness dies | Delivered by the worker from the outbox |

---

## 4. Identity routed by one service

Adapts the round-1 conditions (CX-19, FB-14, CX-08) and operations §3.6 to a service that routes among agents.

### 4.1 What routing is

For every request, the database used is a function of the **verified token** and, for operators, an agent named in the path that the token's roles cover. Nothing in a request body, query string or header selects a database.

| Caller | Where the agent comes from |
|---|---|
| Runtime (`agent API`) | `token.agent`, from the verified claims, only. The runtime API has no agent parameter |
| Operator (`operator API`) | The path `/v1/agents/{agent_id}/…`, checked against the operator's role grants (an `operator` may be limited to named agents) |
| Gateway on behalf of an ingress credential | The credential's registered agent set; the Trigger names its target `agent_id`, which must be in that set |
| `delivery-worker` | The claim returns rows with their `agent_id`; the worker acknowledges by `delivery_id`, and the data service resolves the agent from the row |

### 4.2 Principals and credentials

New 5: **individual operator principals** and **service credentials with scoped rights**. Five kinds, one table in `ao_control` (operations §3.6, moved from per-agent state, because the service needs it before it knows which database to open). Rights and roles are those of [orchestration-and-operators.md §8.2](orchestration-and-operators.md#82-rights-and-roles); this document adds the platform rights `platform.backup`, `platform.restore`, `platform.export`, `platform.recovery_open`, `platform.quotas`, `platform.retire`, `credentials.issue` and `data.erase`, which attach to roles there (built-in role `platform_admin`).

| Kind | Holder | Rights it may hold | Notes |
|---|---|---|---|
| `runtime` | One Harness (one per agent) | `runtime` only | Static secret from a Docker secret (decision 7); later Kubernetes ServiceAccount token. Exchanges for a 15-minute token |
| `operator` | A named person | Roles per agent from `grants.yaml` (`viewer`, `controller`, `approver`, `auditor`, `admin`, `platform_admin`, custom) | Individual; never shared. Authentication provider is pluggable (an identity-provider JWT or an `ao login` token); the approver recorded is this principal |
| `service` | The orchestrator, a monitoring system, a connector container, an adapter registration | The closed list of [orchestration-and-operators.md §1.2](orchestration-and-operators.md#12-credential-kinds): `trigger.submit`, `blobs.upload`, `work.cancel_own`, `results.read:own` or `results.read:agent`, `results.ack`, `artefacts.read` | One agent per credential. **Can never hold** an operator or platform right (approve, answer, promote, declassify, erase, restore, recovery, egress config). Enforced at issuance (the registry refuses) and per request (the authority check ignores a service token for those operations). Callbacks are registered by operators in `grants.yaml`, never by a service credential |
| `relay` | A chat app that fronts people | `assert_identity`, `read_views`, bounded `approve` and `answer`, `trigger.submit` ([orchestration-and-operators.md §8.3](orchestration-and-operators.md#83-grantsyaml)) | Acts for a person only through an identity mapped to a principal; reaches the operator API and the gateway |
| `internal` | `ingress-gateway`, `delivery-worker`, `broker` | `gateway`, `delivery`, `broker` | Reachable only on `ao-internal` |

```sql
principals(principal_id, kind, display_name, state)                     -- operator and service principals
principal_roles(principal_id, role, agent_scope text[] NULL)            -- NULL = all agents
agent_credentials(credential_id, principal_id NULL, agent_id NULL, kind, secret_sha256, state,
                  generation, created_at, activate_at, not_after, revoked_at, revoked_by, reason)
auth_events(id, at, credential_id, incarnation_id, source, result, token_jti, token_exp, prev_hash, hash)
```

A person is recorded by `principal_id` on every approval, answer, promotion, erasure, restore and recovery-open (audited, chained). An orchestrator relays a human's answer only through a `relay` credential that asserts that person's identity within bounds ([orchestration-and-operators.md §8, §9.3](orchestration-and-operators.md#9-human-requests-approval-and-question)) or by presenting *that human's* operator token; a service credential's call is never an approval. This closes FB2-15's "the approver recorded is n8n's service credential".

### 4.3 Tokens, binding and revocation (CX-19, FB-14 conditions)

| Condition | Design in one service |
|---|---|
| Token bound to its issuing credential or revocation generation, checked per request | The 15-minute token carries `sub` (principal), `kind`, `agent` (runtime tokens), `cid` (credential id), `gen` (credential generation), `rg` (the agent's or principal's revocation generation), `inc` (incarnation, runtime only), `jti`, `aud`. Every request checks the signature, expiry, audience and then the in-memory credential table: state `active` or `retiring` and unchanged `gen` and `rg`. The Kubernetes provider later binds the token to the workload identity's generation the same way |
| Immediate revocation | `ao secret revoke` writes the ledger **first** (S-record), then the database row, then updates the local table: effective on the next request on that replica, within `revocation_poll` (2 s) on the others ([§1.6](#16-the-service-is-stateless-in-this-sense)). Token exchange, operator calls and erasure always read the row |
| Rotation with overlap, rate limits, audited issuance | Unchanged from operations §3.6 |
| The service mints the incarnation ID, never self-declared | Registration (`POST /v1/incarnations`, execution §3.3) writes it into the next token |
| Tokens carry identity only; grants checked per request | `agent_grants` (versioned) is read through the cache; `grants.yaml` is operator-owned and never reachable from the runtime |
| A blob hash alone does not grant ownership | An ownership row is created only by uploading the full content; the service verifies the hash (TD-6). Blobs are namespaced per agent, so no cross-agent deduplication reveals whether another agent holds a hash |
| TLS on the runtime hop; the support policy is explicit | Operations §3.2 and §3.9; names become `data.ao.internal`, `gateway.ao.internal`, `pgbouncer.ao.internal`, `postgres.ao.internal` |
| Signing keys | One service replica: generated at start, in memory (operations §2.6). With replicas: in `ao_control`, encrypted with the `ao_signing_kek` secret ([§1.6](#16-the-service-is-stateless-in-this-sense)) |
| Default grant explicit | The grant materialised at registration is written into `agent_grants` (the "own Sessions, own Memory scopes, own queues" of M-1 is a row, not an implication), resolving the contradiction recorded in the ledger |

**What the one service concentrates.** The data service process holds the database passwords of every agent and of the control database. Per-agent roles mean a SQL-injection or a routing bug is contained to one database ([§4.5](#45-routing-never-crosses-databases-how-it-is-enforced)); a **compromise of the process itself** yields every agent's data. This is the cost of topology A and is stated as such: the data service runs with a read-only root file system, no Docker socket, no route to the internet ([§1.3](#13-networks-and-who-may-reach-what)), secrets as files, one non-root uid, and no code from Extensions or plugins (New 2 dropped server-side plugins).

### 4.4 Credential material in the platform (additions to operations §3.7)

| Secret | Held by | Where |
|---|---|---|
| Per-agent Postgres role passwords (`agent_A`, `agent_A_owner`) | `data-service` (runtime role); `ao-provision` and the migration job (owner role); PgBouncer's `userlist.txt` (SCRAM secret) | Docker secrets; the file is generated by `ao deploy` |
| `ao_admin` | `ao-provision` only, for the run | Docker secret mounted into that container |
| `ao_ledger_key` | `data-service`; escrow in the operator inventory | Docker secret |
| Ingress verifiers | `ingress-gateway` (a snapshot) | In memory, refreshed from the internal API |
| Gateway signing key | `ingress-gateway` | In memory, generated at start; the data service learns its public key at registration |

### 4.5 Routing never crosses databases: how it is enforced

Four independent layers; the test plan proves each one alone is enough to stop a misroute ([§8](#8-acceptance-tests-and-verification-plan), P1 to P5).

| Layer | Mechanism |
|---|---|
| **L1: code structure** | The only object that can open a database transaction is `AgentTx`, returned by `AgentRegistry.context_for(agent_id)` and bound to that agent's pool. No function takes a database name, a DSN or a pool. Domain operations receive an `AgentTx`. An import-lint rule forbids `psycopg` outside `ao_data.platform.pools`. The agent id for a runtime request is read once, from the verified token, by middleware |
| **L2: PostgreSQL roles** | `agent_A` has `CONNECT` on `agent_A` only (`PUBLIC` is revoked on every agent database), owns nothing, and cannot read the control database. A pool wired to the wrong database fails to connect. With `auth_type = hba` and `sameuser`, PgBouncer rejects it before Postgres |
| **L3: identity assertion in the transaction** | The first statement of every domain operation is the guard of execution §3.4, extended: `SELECT 1 FROM platform_meta WHERE agent_id = $ctx_agent AND db_uuid = $ctx_db_uuid` and `current_database() = $ctx_db`. Any mismatch aborts the transaction, increments `ao_routing_violation` (a page) and disables that agent's pool. The cost is one indexed row in a statement the operation already runs |
| **L4: pool hygiene** | T1 to T7 guarantee no session state outlives a transaction, so one agent's `SET LOCAL ao.*` values or prepared statements can never be seen by another agent's transaction (and under hardened PgBouncer each agent has its own pool anyway: pools are keyed by database and user) |

Test (P1 to P5): property tests with randomised interleavings and `pool_size = 1`; forged claims (token for A, path, body and header naming B); a deliberately broken resolver (L1 defeated) must be stopped by L2 and then, with L2 defeated, by L3; a nightly canary writes a marker row through the API for each agent and verifies by direct connection that no marker appears in any other database.

**Cross-agent lineage is not routing.** Cross-agent erasure ([§6.3](#63-lineage-ids)) reads and writes several agent databases, but only through a coordinator that opens one `AgentTx` per target, one at a time, under an `internal` principal. It never joins across databases.

### 4.6 What replaces the row-level security between agents

With a database per agent, `agent_id` columns, the per-transaction `SET LOCAL ao.agent_id` and row-level security between agents (TD-9 second layer, TD-11) are dropped (FB2-05 condition "delete in-agent RLS"; FB2-17 leak of "rows hidden by RLS" does not arise). **Scopes inside an agent** still need enforcement: they are filters applied by the query and re-checked after retrieval (MEM-4.1), and the Run authorisation envelope is in MEM-7. That is unchanged by this document.

---

## 5. Backup and restore

Closes CX2-01, CX2-04, FB2-07 and the conditions of CX-04 and FB-16; satisfies operations R-B1 to R-B7. Maintainer decision 1 is kept; this section resolves the choices it left open for the one-cluster topology.

### 5.1 The units, stated

| Operation | Unit | Mechanism |
|---|---|---|
| **Backup** | The whole cluster, continuously | Base backups plus a WAL archive ([continuous archiving](https://www.postgresql.org/docs/18/continuous-archiving.html)) |
| **Checkpoint** | The whole platform, at one instant | A named restore point in the WAL, plus per-agent workspace snapshots and blob manifests, inside one bounded pause (§5.2) |
| **Fleet restore** | The whole cluster, to a checkpoint (or to a time) | PostgreSQL restores "an entire database cluster, not a subset"; CloudNativePG recovery bootstraps a **new** cluster, never in place ([recovery](https://cloudnative-pg.io/docs/1.31/recovery/)) |
| **Per-agent restore** | One agent | A logical export and import (§5.8), or extraction from a scratch cluster restored from the fleet backup |

### 5.2 The fleet checkpoint: a bounded pause that does not copy the database

The pause covers what must be simultaneous and nothing else. The database is **not copied** inside it: the physical backup exists independently (base backup plus archive), and a checkpoint is a *marker* in the WAL. Copying a growing database never has to fit in two minutes (CX2-04).

**State machine, per agent:** `normal → freezing → frozen → normal`, coordinated by the platform backup coordinator (a `data-service` job holding the `backup` heavy slot, started by `ao backup checkpoint` or by schedule). Cadence: every 6 h (*proposal*), and before every `contract` migration and every `ao deploy --finalize` (the rollback floor, operations §2.4).

| Step | Action | Bound |
|---|---|---|
| 0. **Prepare** (no pause) | Open `fleet_checkpoints(id, state='preparing')` in `ao_control`. Pre-copy workspaces if the storage lacks an atomic snapshot (a bulk copy while the agent runs), so the pause only has to copy the delta. GC of blobs is **suspended platform-wide** from this moment (a pin on the checkpoint) until the blob copy completes or the checkpoint is abandoned; the pin is a row, so it survives a process failure | none |
| 1. **Freeze all** | The coordinator sends `freeze` to every agent at the same time. Per agent the data service: stops claiming; stops background jobs; rejects run-scoped writes and Trigger intake with `503 checkpoint_pause` + `Retry-After` (the Harness treats this as an outage pause, operations §2.6, never a crash); waits for in-flight transactions (≤ `statement_timeout`). The Harness, told by the 503, calls the runner's `quiesce{timeout, mode}` (execution §1.4); running tool calls are drained, or, if the runner supports it, frozen (`mode: freeze`, §10.2) | `freeze_deadline` 90 s from the command, for *all* agents |
| 2. **All frozen** | Each agent reports `frozen` (database writers quiet, runner quiesced). If any agent misses the deadline the checkpoint **aborts**: every agent is thawed, the checkpoint is `failed(agent, reason)`, and the coordinator retries after backoff. This repeats up to N times before an alert (R-B2: "give up and retry" must not become "no backups") | 90 s |
| 3. **Capture** | In order: (a) workspace snapshot per agent (an atomic snapshot of the slot volumes where the storage offers one; otherwise the final delta copy); (b) read each agent's blob manifest in a `REPEATABLE READ` transaction (the set of blob hashes referenced) and write it to the checkpoint bundle; (c) record `agent_state` summaries; (d) `SELECT pg_create_restore_point('ao-ckpt-<id>')` on the cluster ([restore points](https://www.postgresql.org/docs/18/functions-admin.html); superuser-restricted by default, so `EXECUTE` is granted to the coordinator's dedicated role); (e) append a `checkpoint` record to the ledger | typically seconds |
| 4. **Thaw** | The coordinator sends `thaw`; the data service resumes, the Harness's retry succeeds, the runner `unquiesce`s. The measured pause is `thaw − freeze` and is exported (`ao_checkpoint_pause_seconds`) | total ≤ 2 minutes (decision 1) |
| 5. **Complete** (no pause) | Copy the blobs in the manifests to the backup target (immutable, so copying after the thaw is safe, TD-14); verify checksums; ship the bundle's metadata with the next WAL segments; set the checkpoint `complete`; release the blob pin. A checkpoint that never completes is `abandoned` after `checkpoint_complete_max` (6 h) and its pin released | background |

**What the pause aligns.** At the restore point no run-scoped write, intake, claim, or background commit happens in any agent database, and no tool process runs or each is frozen. So the database state at `ao-ckpt-<id>`, the workspace snapshot and the blob manifest describe **one instant**, which is the property CX-04's condition asked for ("writers stay quiesced through both captures"). The checkpoint's `workspace_consistency` is `exact` when the storage has an atomic snapshot and the runner could drain or freeze, and `crash-consistent` when it fell back to a copy of a quiet but un-frozen tree; the value is recorded and shown at restore.

**The two-minute budget on the supported storage is measured, not assumed (R-B2, R-B7).** What is inside it: a 503 propagation, a drain or freeze of at most four tool calls per agent, a snapshot call (constant time on snapshot-capable storage), a manifest read (indexed, tens of thousands of rows) and one function call. What is not: any copy of database bytes. On the Docker `local` volume driver there is no atomic snapshot, so the fallback is precopy plus a delta whose time is `O(changed files)`. The acceptance test (P8) measures that on the supported Compose layout and, if the delta cannot fit 90 s, the supported compose configuration requires a snapshot-capable volume (LVM, ZFS, btrfs, XFS reflink or a CSI snapshot), stated in the deployment docs.

### 5.3 Base backups, WAL archive and retention

| Item | Design |
|---|---|
| Base backup | Weekly full and daily incremental (`pg_basebackup --incremental` from PostgreSQL 17, [incremental backups](https://www.postgresql.org/docs/18/continuous-archiving.html)); `pg_combinebackup` at restore. The operator must keep the chain: "PostgreSQL has no built-in mechanism to figure out which backups are still needed" |
| WAL archive | `archive_command` to the backup target, `archive_timeout = 60s`; a verifying wrapper that refuses to overwrite and returns success only for an identical pre-existing file (documented requirement) |
| Tool | **Open** ([§12](#12-open)): raw `pg_basebackup` plus a script, or pgBackRest, WAL-G, or Barman Cloud under CloudNativePG (the plugin interface, [backup](https://cloudnative-pg.io/docs/1.31/backup/)). Requirements are fixed here: continuous archive, base backups, restore to a named restore point, verification, retention |
| Retention | 30 days by default (M-5): base backups, WAL, checkpoint bundles, ledger segments of the R-classes. Erased data stays in them until they expire ([§6.6](#66-the-guarantee-and-its-boundary)) |
| Verification | A restore drill every month into scratch (P9), including a checkpoint restore and a per-agent extraction; "a backup not restored is not a backup" |
| Placement | A different disk and, in production, a different failure domain from `postgres` and the ledger volume |

### 5.4 The ledger

The ledger holds what a restored database cannot know. It is **small**, **append-only**, **hash-chained**, **content-free** and **outside every database**.

| Aspect | Design |
|---|---|
| Format | JSON Lines segments, `{seq, class, at, agent, key_hmac, body, prev_hash, hash}`; `hash = H(prev_hash ‖ canonical record)` |
| Keys | Every identifying value (subject tokens, dedup keys, recipient identifiers) is an HMAC-SHA-256 under `ao_ledger_key`, a secret held outside every database. The ledger therefore never holds an erased subject, a dedup key's content or a recipient address (decision 8; FB2-20) |
| Classes | **E** erasure and redaction (hashed subject keys, scope, `erasure_id`, lineage IDs); **S** security (credentials revoked or rotated, Memory `held` and `rejected` review decisions, consumed approvals, declassifications, retirements); **R** control-plane receipts: `intake` (`operation_id`, which is the correlation ID when there is one, HMAC of the dedup key, accepted time, lineage IDs), `fire` (`schedule_id`, `fire_time`, Work-item id), `delivery` (`delivery_id`, `operation_id`, `result_id`, `claimed`/`acked`, and the receiver's processing acknowledgement when the callback requires one), `spend` (per agent per local day, the high-water mark of reserved plus settled cost, written every 60 s or every USD 0.25; written only for an agent that has a daily Budget); **M** `mark` (a sequence number, every 30 s) and `checkpoint`, `timeline` |
| Write order | **Ledger first, then the database commit that makes the change visible** (R-B5). For `intake`: group commit, fsync, then the database transaction, then `202`. A crash between the two leaves a receipt for an operation the database never saw, which is the conservative case: the operation is treated as *accepted but unknown* at restore |
| Failure | If the ledger cannot be written, the operation fails closed: intake `503`, schedule not fired, approval not consumed. Exception: a **restrictive** security action (revoke, erase) may be applied locally first with the operator flag `--force-local`, recorded as `ledger_pending`, and ledgered as soon as the ledger is back, alerted until then |
| Durability and independence | A volume separate from every database volume, `fsync` per group commit (≤ 5 ms batching). **Shipped** to the backup target with the WAL on the same cadence (segments of 1 MiB or 60 s, `ao_ledger_ship_lag`), with object lock where the target supports it. This is the "independently durable" store CX-04's condition asks for: the loss of the Postgres volume does not take the ledger with it, and the loss of the host does not either once shipped |
| Retention | E and S records indefinitely (tiny, hashed). R and M records for `backup_retention + dedup window + 1 day` (about 32 days) |
| Verification | The chain is verified at service start and before every replay; a gap or a broken hash stops the start and pages |

### 5.5 Recovery: ledger receipts

What a restore loses, and what finds it again (CX2-01's three counterexamples):

| Lost with the restore | Why the checkpoint design alone misses it | What recovers it |
|---|---|---|
| A Work item accepted and completed **after** the checkpoint | Nothing in the restored database to block | The `intake` receipt (`operation_id`, dedup HMAC). Re-submission of the same key is answered `409 lost_in_restore` with the receipt, not accepted as new work, until an operator decides (§5.7) |
| A schedule firing after the checkpoint | The restored bookkeeping makes the fire eligible again | The `fire` receipt `(schedule_id, fire_time)`: those fire times are **never** re-fired, the missed-run policy does not apply to them, and they are listed as `fired_unknown` |
| An outbox delivery that succeeded after the checkpoint | The row is `pending` in the restored database and would be sent again | The `delivery` and `acked` receipts: the row is marked delivered, not resent; deliveries whose operation no longer exists are listed in the recovery report |
| Spend after the checkpoint | A daily Budget, when one is set, restarts from the old total | The `spend` high-water mark: the restored day's spent amount is set to `max(database, ledger mark)`; operations R-B4 still applies: remaining Budget is zero until an operator accepts this floor or reconciles with the provider's usage report (`ao budget reconcile`). An agent with no daily Budget has no cap to restore, but its spend is still reconciled against the provider's report |
| Revoked credentials, erasures, Memory review decisions, consumed approvals | Reappear in a restored database | The S and E records, replayed idempotently |

### 5.6 Recovery mode: fail-closed, per agent

Entered automatically; left only by an operator act.

**Detection (so that a missed manual step cannot leave an agent open).** At every start the data service compares the ledger with the databases:

1. **Timeline.** `SELECT timeline_id FROM pg_control_checkpoint()` against the last `timeline` record in the ledger. A completed archive recovery creates a new timeline ([timelines](https://www.postgresql.org/docs/18/continuous-archiving.html)), so a change means a restore happened.
2. **Marks.** `platform_marks` in `ao_control` receives the same `mark` sequence as the ledger (ledger first). If the ledger's last mark is more than 2 ahead of the database's, the database is behind: a rollback of the volume or a snapshot restore, which does not change the timeline.
3. **Logical import** sets recovery mode itself (§5.8).

On detection every agent (fleet restore) or the imported agent gets `agents.state = 'recovery'` and `agent_state.mode = 'recovery'` (execution §3.1) **before** any listener serves it.

**What recovery mode does (R-B3):**

| Surface | Behaviour |
|---|---|
| Intake | Rejected `503 recovery_mode` with `Retry-After`; no obligation is accepted. Orchestrator retries are safe because identities survive in the ledger |
| Run claims | None. No model calls, so no spending |
| Schedules | Fire is disabled; catch-up is disabled; `fired_unknown` set from the ledger |
| Outbox delivery | `delivery-worker` receives no claims for this agent |
| Maintenance, Memory | Disabled until `stats-fold` reconciliation, HNSW validity (`indisvalid`) and rebuild, and ledger replay (MEM-11.1) |
| Tokens | All access tokens are invalidated by bumping every credential's `rg`; the Harness re-exchanges. Credentials issued after the checkpoint are unknown to the restored registry: that agent cannot authenticate until an operator issues a new one (fails closed) |
| Work items | Every item `queued`, `running`, `resumable`, `parked` or `blocked` at the checkpoint becomes `blocked(restore_review)` (decision 1; execution §5.6). Parked Runs' Human requests are held, not expired |
| Read APIs, operator API | Available (operators must inspect) |

**Reconciliation steps (the "gate"):**

1. **Ledger replay**: E and S records, idempotent by `(class, key_hmac)`; deletion epochs and tombstones are re-applied before any channel is enabled (MEM-9.3), so deleted data cannot reappear.
2. **Receipt reconciliation**: every R-record newer than the checkpoint is matched to the restored database and gets a disposition: `present` (also in the database), `lost` (not in the database), `delivered`, `fired`. The coordinator writes the **recovery report** (`ao restore report`): lost operations with their `operation_id`s, lineage IDs and delivery receipts; fired schedule times; spend floor; items blocked. It is also available to the orchestrator through the gateway (`results.read:agent`), so downstream workflows can void or re-trigger deliberately; `ao results reconcile` compares the ledger's `result_id`s with the orchestrator's view (`GET /v1/results?after=`, [orchestration-and-operators.md §4.6](orchestration-and-operators.md#46-replay-lookup-and-reconciliation)) (FB2-07's "post-restore reconciliation report").
3. **Spend** (§5.5).
4. **Workspaces**: restore tooling restores each slot volume from the checkpoint snapshot (or leaves it), assigns a new `workspace_id` and records the mapping `old → new` and the checkpoint id (execution §5.5: a restore must always produce a mismatch). `ao work unblock <id>` for `restore_review` offers `--accept-restored-workspace` (records the new identity as expected) or `--workspace-reset` (§10.2).
5. **Item review** (`ao recovery review --agent A`): the list of blocked items with evidence: *"intake receipt present and a delivery or fire receipt after the checkpoint"* (possibly completed in the lost timeline, so a re-run may repeat external effects) versus *"no later evidence"*. Bulk actions: `release` (back to `resumable`/`queued`), `fail`, `leave`. A re-run of a `lost` operation requires explicit `rerun`, which lifts the `409 lost_in_restore` for its key and writes an S-record.
6. **External effects of lost operations** cannot be reconciled automatically: there is no journal for them (decision 1 declined an effect ledger). The broker's effect receipts ([trust-and-egress.md §5.7](trust-and-egress.md#57-the-request-log)) list effects made after the checkpoint and go into the recovery report as evidence only; nothing is retried or reconciled from them automatically. For Work items whose journal exists in the restored database, the declared `idempotency: reconcile` queries of execution §5.3 run as usual. For everything else nothing is re-executed without an operator decision, and the report names each unresolved operation. This is the price of dropping the effect ledger: broader quarantine, not blind replay.

**Open.** `ao recovery open --agent A` (role `platform_admin`; individual principal, audited, S-record) is accepted only when steps 1 to 4 are done and every blocked item has a disposition or the operator explicitly leaves it blocked. There is no automatic exit. Opening is per agent, so a fleet restore opens agents in priority order.

### 5.7 Dedup keys and schedule fires that survive restore

Both live in the database (for speed, TD-13) and as `intake` and `fire` receipts in the ledger (for survival). At intake and at fire the service checks the database; in recovery mode, and for keys older than the checkpoint, it also consults the ledger index (an in-memory map rebuilt from the R-records at start, bounded by the dedup horizon). A key that exists only in the ledger is **never** treated as new. Expired keys: an identity that expires after the supported dedup horizon is not silently re-accepted as a new operation but rejected with `410 operation_expired` for operations that carry an explicit `operation_id` (CX2-06, orchestration contract).

### 5.8 Restoring one agent: logical export and import

Two routes, both documented and tested:

**A. From the live platform (planned moves, periodic per-agent safety copies).** `ao export --agent A`:

1. Freeze **one** agent (§5.2 steps 1 to 4, single agent): in the pause, take the workspace snapshot and, in a held-open `REPEATABLE READ` session, call `pg_export_snapshot()` and read the blob manifest ([snapshot synchronisation](https://www.postgresql.org/docs/18/functions-admin.html): the snapshot is available "only until the end of the transaction that exported it"). Thaw. The pause covers snapshot creation, not the dump.
2. Run `pg_dump -Fd -j 4 --snapshot=<id>` over a direct connection under the `export_import` heavy slot. `pg_dump` makes consistent exports while the database is in use and does not block readers or writers ([pg_dump](https://www.postgresql.org/docs/18/app-pgdump.html)); `-j` opens `njobs + 1` connections (counted in §2.1). The exporting session is held for at most `export_max` (4 h); it holds back vacuum in that database only.
3. Bundle: dump directory, blob manifest and blobs, the workspace snapshot, the agent's registry row (no credentials), the platform's E and S ledger records **for the whole platform** up to now, the schema version and extension versions, the source cluster id, the checkpoint timestamp, a manifest of hashes. Retention follows the 30-day backup rule and is listed in the erasure inventory.

**B. From the fleet backup (agent A is damaged; the others are fine).** `ao restore --agent A --from-checkpoint C --scratch`: start a scratch Postgres of the same major version and extensions, restore the base backup, replay to `recovery_target_name = 'ao-ckpt-C'` with archiving disabled, `pg_dump` database `agent_A`, destroy the scratch cluster. **Scratch capacity is the size of the whole cluster** (physical recovery cannot take a subset) plus WAL replay space; time is a full restore. This is the supported way to extract one agent from a backup, and it is slow by design; it exists so a single agent never forces a fleet rewind (CX2-04).

**Import** (`ao import --bundle B [--as agent_A2]`, role `platform_admin`):

1. Provision a **new** database and roles exactly as §1.4 (new `db_uuid`; under a new name, or the same name after the old database was retired).
2. `pg_restore --section=pre-data --section=data`, then run `ao-data migrate` if the bundle's schema is older (expand/contract, operations §2), then `pg_restore --section=post-data` under the `index_build` slot: indexes, including HNSW, are **rebuilt** from definitions (logical restore does not carry index pages); `maintenance_work_mem` is set for the build. Memory's channels stay off until MEM-11.1's checks pass. Run `ANALYZE`.
3. Restore the blob set; restore the workspace into the slot volumes with a new `workspace_id`.
4. Replay the platform's E and S records dated after the bundle's checkpoint (erasures and revocations), then enter **recovery mode** (§5.6): a per-agent import is a rewind of that agent against the rest of the platform, so the same gate, the same `restore_review` blocking and the same reconciliation apply. Because the ledger is platform-wide, the report also lists the `delivery` receipts and lineage IDs this agent emitted after the bundle's checkpoint, so the operator and the orchestrator can void work other agents did on it (§6.3).
5. Issue new credentials (the bundle carries none).

### 5.9 Point-in-time recovery

| Position | Statement |
|---|---|
| **Fleet-wide PITR: supported.** | Restore the cluster to any time covered by the base backups and the archive, up to the retention (30 days), or to a named checkpoint. Recovery stops at the target; a new timeline is created ([timelines](https://www.postgresql.org/docs/18/continuous-archiving.html)). The workspace volumes cannot follow an arbitrary time: they are restored from the nearest preceding checkpoint or left as they are; either way their identity does not match, and every unfinished Work item is blocked (§5.6) |
| **Per-agent PITR: not supported.** | PostgreSQL's physical recovery is cluster-wide. A single agent can be restored **to a checkpoint** only (§5.8 B), or **to a time** by taking route B and replaying to a time (the same scratch cluster, `recovery_target_time`) then importing |
| **Why checkpoints are the primary promise** | A checkpoint is the only point at which the database, workspace and blob set are known to be aligned. PITR gives a database-only point with smaller loss |

### 5.10 RPO and RTO (targets until measured, R-B7)

| | Statement |
|---|---|
| **RPO, restore to a checkpoint** | The time since the checkpoint, at most the cadence: **6 h** (*proposal*) |
| **RPO, fleet PITR** | At most `archive_timeout` plus archive lag, about **1–2 minutes**, when the WAL archive survived the failure. If the archive was lost with the host, the RPO is the age of the last shipped state: the last base backup. The ledger is shipped on the same cadence, so the R-records for the lost interval survive with the archive; they matter even though the database state is lost |
| **RPO of the ledger** | The ledger's own shipping lag (60 s). Records not yet shipped when the host is lost are the window in which an operation's receipt can vanish with the database: this is stated, and `ao_ledger_ship_lag` alerts on it |
| **RTO, fleet restore** | `T_base_restore (size ÷ throughput) + T_wal_replay (WAL since the base backup ÷ replay rate) + T_reconcile (parallel across agents, operator time for review)`. Target: **under 4 hours** to recovery mode with all agents restored at the sized data volume. Operator review is additional and is not bounded |
| **RTO, per-agent import** | `T_pg_restore (data) + T_index_build (HNSW at the agent's Fact count) + T_blobs`. Target **under 2 hours** at 10 GB with the Memory channels off; the HNSW build time at 1M vectors is not verified ([MEM-11.2, operations §10](operations.md)) |
| **RTO, per-agent from backup (route B)** | Fleet restore time plus the dump and import |

The numbers are targets, to be replaced by the monthly drill (P9). Disk sizes: 30 days of archive at 1–15 GB/day is 30–450 GB plus one to four base backups.

### 5.11 Erasure and security replay (CX-04, FB-16)

Restore and import replay **all** security state: revoked credentials and secrets, Memory `held` and `rejected` review decisions, consumed approvals (so a consumed approval cannot be consumed twice), declassifications, retirements, and erasures. Replay is **durable** (the ledger is not changed by it), **idempotent** (keyed by `(class, key_hmac)`) and happens **before** any listener, Channel, job or delivery for that agent is enabled. Where a replayed record refers to an ID the restored database no longer has or has reused, the record is applied by content key (subject token, source entry key) rather than row id and logged `no_target` if nothing matches (FB2-07's "IDs reused").

---

## 6. Erasure inside the platform

New 1. The guarantee is complete **inside the platform**; the boundary is documented in [§6.6](#66-the-guarantee-and-its-boundary). The per-agent mechanics (tombstones, deletion epochs, subject index, cascade registry, re-derivation) are Memory's (MEM-9) and the operations spec's; this section is the platform coordination.

### 6.1 Reach

`ao delete --subject S [--sweep]` (role `operator`; a `service` credential can never erase) erases across **every** agent database on the platform, not only the one that received the request, because the subject may be in any agent's Sessions, Memory, Work items, outbox, document store or blobs.

| Store | How it is reached |
|---|---|
| Agent databases (Sessions, Work-item payloads, Facts, Observations, embeddings, decision logs, idempotency results, delivery records, config and prompt snapshots, **documents**) | One erasure job per agent database, run by the data service under its own `AgentTx`, using that agent's subject index and cascade registry (MEM-9.4, MEM-9.5) |
| Blobs | Deleted per agent by the cascade; erasure overrides expiry and pins **except** backup pins (the backup copy is outside, §6.6); GC removes the bytes |
| Archived Session and Fact partitions | Reads through the archive apply the tombstone filter at once (erased data is not returned). The archived objects are **rewritten without the matched rows**: immediately when a partition is unarchived, and otherwise by the background `archive_rewrite` job under the `archive` slot, within `erasure_archive_sla` (*proposal*: 7 days). Versioned buckets have the old object versions purged. Status shows per erasure: `rewrite_pending` with the count, then `complete` |
| Workspace files | A `workspace_sweep` maintenance Work item per agent, executed by the Harness through the runner's `fs.*` operations: candidates from the subject index (paths that were recorded in provenance) and the keyword sweep (decision 8), **operator-reviewed** before deletion. The result (files matched, removed, left) is recorded per agent. Needs the runner interface in §10.2 |
| Slot volumes after `wipe`, `stash` blobs, `recovered` marker entries | Listed in the inventory (execution §11.3) and treated as above |
| The **control database** | Holds no content; it holds IDs, hashed keys and counters. Erasure of an agent's data does not need it, except the lineage index (§6.3) |
| The ledger | Hashed keys only (decision 8; §5.4). It records that an erasure happened, not whom |

### 6.2 Protocol

1. **Request.** The operator API computes the subject's token set (normalised alias tokens and bigrams, HMAC'd as in MEM-9.4) and writes an **E-record** to the ledger first (`erasure_id`, `subject_hmacs`, scope, requester principal), then an `erasure_jobs` row in `ao_control`.
2. **Fan-out.** One child job per registered agent, as a leased maintenance Work item of kind `erasure` in that agent's database (so it follows execution §4.7: epochs, one writer per scope) executed by the data service. Agents in recovery mode run these jobs first.
3. **Cascade by lineage** ([§6.3](#63-lineage-ids)): for every item erased, its lineage IDs are looked up and child jobs `erase_by_lineage` are created in every agent that received derived content.
4. **Callbacks** ([§6.4](#64-callbacks-and-governed-references)): `erasure.requested` is sent at step 1, `erasure.completed` at the end.
5. **Completion** is reported per agent (`done`, `done_with_exclusions: [...]`, `rewrite_pending`), and for the erasure as a whole. An agent that cannot be reached (frozen, recovery mode, retired) is `pending` and the erasure is not `complete`.
6. **Re-run after restore.** The E-record is replayed by key (§5.11).

### 6.3 Lineage IDs

Cross-agent copies exist because the orchestrator passes derived content from agent A to agent B. The platform records that path.

- **Where they live.** Every Result and every artefact exported by an agent has a lineage ID: its `result_id` or `artefact_id` ([orchestration-and-operators.md §3.2](orchestration-and-operators.md#32-envelope)), a random identifier created when it is written. Every Work item that is created from content that carried lineage IDs records them (`lineage_ids[]` in the intake envelope, §3.4; an attested part contributes its Result's ID and its artefacts' IDs). Every Result of that Work item inherits their union plus its own, so a chain A → B → C carries all the IDs.
- **The index.** `ao_control.lineage_refs(lineage_id, agent_id, ref_kind, ref_id, created_at)` is written by the data service in the same step that stores the envelope (ledger first for the `intake` receipt, which carries the IDs; the index row is the queryable form). It is **content-free**: IDs and references only.
- **Cascade.** Erasing Session entries, Facts or an artefact in A finds their lineage IDs; the index returns every `(agent, ref)` that received derived content; child jobs erase or redact those items in each agent through that agent's own cascade registry (derived Facts, Observations, compaction summaries, Run notes, outbox rows, document-store entries that cite the lineage). Transitive by construction.
- **What it does not cover.** Content that reached an agent through a path that did not carry lineage IDs (an orchestrator that dropped the field, a human who pasted text). The subject index and the sweep still search every agent for the subject itself; lineage is the exact path, the sweep is the net.
- **Trust.** Lineage IDs are provenance, not trust. A downstream agent's trust for the content is the minimum rule of [orchestration-and-operators.md §6.2](orchestration-and-operators.md#62-the-rule) (the credential's ceiling, the declared trust and any attestation); the envelope carries both the lineage IDs and the trust inputs.

### 6.4 Callbacks and governed references

**Callbacks.** An operator registers an erasure callback in `grants.yaml` as a callback of kind `erasure` with `events: [erasure.requested, erasure.completed]` ([orchestration-and-operators.md §4.1](orchestration-and-operators.md#41-callbacks)); a `service` credential can never register one. The `delivery-worker` delivers `{event, erasure_id, at, lineage_ids[], agents_reached[], status}`: **no subject, no content**, signed (HMAC over the body with the callback's secret), retried with backoff, idempotent on `event_id`. Receivers (n8n and others) use it to erase their own copies. Callbacks follow the same outbox and ledger rules as deliveries.

**Governed references.** Recommended over copies. An artefact is a blob with an `artefact_id` and a `lineage_id`; the gateway serves it at `GET /v1/artefacts/{artefact_id}` with the **signed, time-limited link** of [orchestration-and-operators.md §5](orchestration-and-operators.md#5-artefact-export) (an HMAC bound to the requesting credential, readable only under its grant). Whoever outside the platform only needs to look is given the link, not the bytes, so the content stays inside the platform's deletion, grants and backup boundary; erasing the artefact turns the link into `410 Gone` everywhere at once. Content that must reach another agent moves as a `blob` part of a Trigger, next to the producer's attestation and `lineage_ids[]` (orchestration §5, §6), which records the lineage edge at intake; no agent reads another agent's storage. `lineage_ids[]` is carried either way. Copies of text in Results remain possible and are covered by lineage, not by the link.

### 6.5 Within a restore or import

Erasures requested after a bundle or checkpoint are replayed by the E-records (§5.11); their callbacks are **re-sent** after recovery opens if the delivery receipt is absent. Per-agent bundles and fleet backups contain erased data until they expire (30 days by default, M-5); the documentation says so.

### 6.6 The guarantee and its boundary

Inside the platform, erasure completes within `erasure_archive_sla` for archives and immediately for live stores (access is revoked at once; blobs by GC). **Outside the guarantee**, documented to operators:

| Outside | Why | What the platform does |
|---|---|---|
| Backups, checkpoint bundles, per-agent exports, WAL archive and shipped ledger segments | Immutable until expiry (30 days) | Replays E-records after any restore or import; lists them in the inventory |
| The orchestrator's stores (n8n execution data, Wait-node state) and recipients of deliveries | Copies the platform handed over | `erasure` callbacks with lineage IDs; governed references; documentation of the integration |
| Data already sent to a model or embedding provider | Decision 8 | Nothing |
| The `content` telemetry profile's exported content | Decision 2 | Warning at startup |
| Operator-held files outside the workspace | Not platform state | None |

---

## 7. Application document store

New 2: server-side Application plugins are dropped (FB2-21); applications get a scoped per-agent document store instead.

| Aspect | Design |
|---|---|
| Model | Collections of JSON documents per agent, in the agent database (`app_docs`), no cross-agent access. Document identity `(collection, key)`; `version` integer; `etag` |
| Operations | `PUT /v1/docs/{collection}/{key}` with `If-Match` (create with `If-None-Match: *`), `GET`, `DELETE` (`If-Match`), `GET /v1/docs/{collection}?prefix=&limit=&cursor=`, `POST /v1/docs/{collection}:batch` (≤ 100 operations in one transaction). Optimistic concurrency by ETag (TD-6); conflicts are `412` |
| Grants | A grant names collections with `read`, `write`, `delete`. A collection is created by an operator in `grants.yaml`, never by the runtime. A Run's authorisation envelope (MEM-7) applies to documents that carry a scope label |
| Limits | Document ≤ 256 KiB; collection count, documents per collection and bytes per collection set at deploy; all counted in the agent's byte quota and write rate ([§2.4](#24-byte-quotas-what-postgres-can-and-cannot-enforce)) |
| Indexes | Declared in `agent.yaml` (`docs.collections[].indexes` on named JSON paths); created by `ao deploy` through the migration job (DDL never runs in the service, FB-21). Undeclared queries are key and prefix only |
| Provenance and trust | Each document records the writing principal and the writing Run's trust and provenance (as Objective checklist entries do, MEM-8.3), so a tainted Run's writes are labelled |
| Erasure, backup, export | Documents are in the subject index, the cascade registry, the logical export and the fleet backup like every other table |
| Not provided | Triggers, stored procedures, server-side code, cross-document transactions across collections of different agents |

---

## 8. Acceptance tests and verification plan

Each is a named test; failures change the design, not the test. "Real Postgres" means a throwaway cluster with a real PgBouncer in transaction mode (testcontainers).

| # | Test |
|---|---|
| P1 | Routing property test: 20 agents, randomised interleavings of operations on `pool_size = 1`; every row appears only in its agent's database |
| P2 | Forged routing: a token for A with path, body, query and header naming B; each is ignored or rejected; no byte of B is read or written |
| P3 | Layer independence: (a) wire the resolver to the wrong pool with L2 and L3 on: Postgres refuses; (b) with L2 weakened (grant `CONNECT` on all), L3 aborts the transaction and increments `ao_routing_violation`; (c) PgBouncer `hba` + `sameuser` rejects role A on database B **[INFERENCE: verify]** |
| P4 | Pooled state: two clients on one server connection; after each transaction `current_setting('ao.x', true)`, `statement_timeout`, prepared statements and temp objects show no leakage; a lint fails on `SET `, `LISTEN`, `pg_advisory_lock(`, `PREPARE`, `WITH HOLD` in service code |
| P5 | Nightly canary: a marker row per agent through the API; direct connection proves no marker elsewhere |
| P6 | Connection budget: `ao deploy --plan` refuses a 21st agent; an agent that opens 100 parallel requests is capped at its allocation and the other 19 keep their latency |
| P7 | Abusive-agent load test (R-G6): one agent at 10× its limits (writes, intake, vector queries, index build) while 19 run at target; none of the 19 exceeds its stated degradation limit; the abuser hits quota or `429` |
| P8 | Checkpoint: pause measured on the supported Compose storage with 20 agents; abort and retry when one agent misses the deadline; consecutive-failure alert; manifests exact; GC pinned and the pin survives a coordinator kill |
| P9 | Restore drill (monthly): restore to a checkpoint into a new cluster; to a time; per-agent route B; per-agent import with the HNSW rebuild; measure RTO; confirm recovery mode and the blocked items |
| P10 | Post-checkpoint loss (CX2-01): after a checkpoint run a schedule fire, an intake that completes, and a delivery that is acked; restore; prove none is repeated, the schedule's fire times are `fired_unknown`, the delivery is not resent, the intake key answers `409 lost_in_restore`, spend is floored |
| P11 | Tablespace full: fill one agent's tablespace volume; only that agent's writes fail with `53100`; others continue; no PANIC **[INFERENCE]** |
| P12 | `pg_wal` pressure: fail the archive; stage cutoffs 1 to 3 fire at their thresholds; runway alert fires first |
| P13 | Ledger: kill the data service between ledger append and database commit at every point; chain verification; a corrupted record stops start; shipping lag alert |
| P14 | Detection: restore by timeline change, by a volume rollback (marks), by an import; each yields recovery mode before any listener serves |
| P15 | Erasure: a subject present in A and, via lineage, in B and C; blobs, archived partitions (rewrite within the SLA), a workspace file via sweep; callback payload contains no subject; a restore replays it |
| P16 | Ingress: public flood hits only the gateway; a compromised gateway (test double) cannot reach operator or agent routes or exceed a ceiling; a `service` token is refused on every approve, promote, erase, restore and recovery route |
| P17 | Delivery worker: a `failed` Outcome is delivered with the Harness stopped; duplicate delivery is harmless to a deduplicating receiver |
| P18 | Document store: ETag conflicts, quota counting, grants, erasure and export |
| P19 | Transaction-mode: protocol prepared statements on and off against PgBouncer 1.26.1; `RECONNECT` after a column-adding migration clears `cached plan must not change result type` |
| P20 | Gateway adapters: for each built-in adapter (generic signed webhook, GitHub, Slack) a valid, a forged, a replayed and a body-mismatched request; the Work item carries the adapter registration's ceiling and nothing the sender claims; the signing secret is readable from no Harness, runner or agent-API response |
| P21 | Connector: a polling connector submits through the Trigger API at its ceiling; its source credentials come only through the broker; killing it loses no Trigger already accepted; it cannot reach `ao-data`, the operator API or the agent API |
| P22 | The Harness opens no inbound port (a port scan of every Harness container finds none), and an Extension that tries to bind a listener or register an inbound Channel is refused at `ao deploy` |
| P23 | Delivery rendering: a redaction applied after a Result was delivered takes effect on a replay; the worker's container holds no database credential and no template engine; a delivery template that tries to add a recipient, URL or credential is rejected at `ao deploy` |

---

## 9. External facts relied on

| Fact | Source |
|---|---|
| Transaction pooling breaks `SET`/`RESET`, `LISTEN`, `WITH HOLD`, SQL `PREPARE`, session advisory locks; `NOTIFY` and protocol-level prepared plans work (with `max_prepared_statements`) | [PgBouncer features](https://www.pgbouncer.org/features.html) |
| `max_prepared_statements` default 200; `RECONNECT` after migrations; per-database `pool_size`, `reserve_pool_size`, `max_db_connections`, `max_db_client_connections`; `query_wait_timeout`; `transaction_timeout`; TLS and `auth_type` settings; SCRAM secrets must match when no forced user; HBA supports `sameuser` | [PgBouncer config](https://www.pgbouncer.org/config.html) |
| 1.26.1 fixes an authentication bypass and two unauthenticated denial-of-service bugs | [PgBouncer 1.26.1](https://www.pgbouncer.org/2026/10/pgbouncer-1-26-1) |
| psycopg supports PgBouncer prepared statements from 3.2 with PgBouncer 1.22+, `max_prepared_statements > 0`, libpq 17 (or `prepared_max=None`) | [psycopg prepared statements](https://www.psycopg.org/psycopg3/docs/advanced/prepare.html) |
| `SET LOCAL` lasts only till the end of the current transaction | [SET](https://www.postgresql.org/docs/18/sql-set.html) |
| `NOTIFY` queue (8 GB): a full queue fails `NOTIFY` transactions at commit; a listening session in a long transaction blocks cleanup | [NOTIFY](https://www.postgresql.org/docs/18/sql-notify.html) |
| Advisory locks at session and transaction level; `pg_locks.database` | [explicit locking](https://www.postgresql.org/docs/18/explicit-locking.html), [pg_locks](https://www.postgresql.org/docs/18/view-pg-locks.html) |
| Continuous archiving restores an entire cluster, not a subset; a full `pg_wal` file system causes a PANIC shutdown; archive failure accumulates WAL; `archive_timeout`; incremental backups; recovery targets; a new timeline after recovery; tablespace caveats | [continuous archiving](https://www.postgresql.org/docs/18/continuous-archiving.html), [WAL config](https://www.postgresql.org/docs/18/runtime-config-wal.html) |
| `pg_create_restore_point` creates a named recovery target (superuser by default); `pg_export_snapshot` is valid until the exporting transaction ends; `pg_database_size` | [admin functions](https://www.postgresql.org/docs/18/functions-admin.html) |
| `pg_dump` is consistent under concurrent use, `-j` uses `njobs + 1` connections, `--snapshot` | [pg_dump](https://www.postgresql.org/docs/18/app-pgdump.html) |
| Tablespaces: a database's tablespace holds its catalogs and temp files; tablespaces are not autonomous and cannot be backed up individually | [tablespaces](https://www.postgresql.org/docs/18/manage-ag-tablespaces.html) |
| `CREATE DATABASE` and `CREATE TABLESPACE` synopses have no size limit; `CONNECTION LIMIT` is approximate and not applied to superusers or background workers | [CREATE DATABASE](https://www.postgresql.org/docs/18/sql-createdatabase.html), [CREATE TABLESPACE](https://www.postgresql.org/docs/18/sql-createtablespace.html) |
| `max_connections` default 100; `reserved_connections`; `temp_file_limit`; `maintenance_work_mem` | [connection](https://www.postgresql.org/docs/18/runtime-config-connection.html), [resource](https://www.postgresql.org/docs/18/runtime-config-resource.html) |
| `max_slot_wal_keep_size` default `-1` (unlimited retention by slots) | [replication settings](https://www.postgresql.org/docs/18/runtime-config-replication.html) |
| `ALTER ROLE … SET` applies a configuration default to a role | [ALTER ROLE](https://www.postgresql.org/docs/18/sql-alterrole.html) |
| CloudNativePG recovery bootstraps a **new** cluster, not in place; physical backups only, `pg_dump` is not managed; the `Pooler` sets only the `*` fallback database; tablespace add or remove needs a new base backup; a separate `walStorage` volume; a single cluster per database is the vendor recommendation | [recovery](https://cloudnative-pg.io/docs/1.31/recovery/), [backup](https://cloudnative-pg.io/docs/1.31/backup/), [pooling](https://cloudnative-pg.io/docs/1.31/connection_pooling/), [tablespaces](https://cloudnative-pg.io/docs/1.31/tablespaces/), [storage](https://cloudnative-pg.io/docs/1.31/storage/), [FAQ](https://cloudnative-pg.io/docs/1.31/faq/) |

Not verified against a primary source (**[INFERENCE]**), each a test in §8: that a full tablespace volume produces a per-agent `ERROR` and never a server stop (P11); that PgBouncer `hba` with `sameuser` rejects a cross-database request as documented (P3); the full-page-write multiplier of the WAL volume; the shared notification queue's cross-database coupling (T2 is conservative either way); whether CloudNativePG's per-agent `Pooler` or a self-managed PgBouncer fits better; the checkpoint pause on the Docker `local` volume driver (P8); HNSW build time at 1M vectors; Docker Desktop on macOS storage behaviour for snapshots.

---

## 10. Interfaces and amendments to other documents

### 10.1 Amendments to existing documents

| Document | Change |
|---|---|
| ADR-0015 | Applied: topology (one data service, a database per agent behind PgBouncer; "each agent has its own data service" is removed) and the targets of §0.4. The rejected option "a fully separate data layer per agent" stays (FB2-05) |
| ADR-0018 | Applied: replaces ADR-0013. "Two containers on a private network" becomes the platform of §1; the data service holds the credentials of all agent databases (§4.3, stated as a cost); the gateway holds none |
| ADR-0014 | Applied: one data service routing by credential; the token adds `kind`, `cid`, `gen`, `rg`; principals and roles (§4.2) |
| `technical-decisions.md` | **TD-6**: `GET /v1/work/stream` wakes in process and polls; no `LISTEN` (T2). **TD-8**: `/v1/auth/token` is on the agent API, operator and service tokens differ by audience. **TD-9, TD-11**: drop `agent_id` columns, `SET LOCAL ao.agent_id` and RLS between agents; keep scope enforcement. **TD-10**: add `agent_A_owner`, `agent_A`, `agent_A_ro`, `ao_admin`, the control roles. **TD-13**: advisory locks transaction-level only. **TD-14**: per-agent blob namespaces. **TD-4**: the runner uses a direct connection and a transaction-level or session lock on it |
| `architecture.md` | Flow: one `data-service` and PgBouncer for all agents; the HTTP Channel's inbound half is the gateway (Communication row); Data layer row: the platform of §1; Recovery row: recovery mode |
| `deploy/docker/README.md` | A platform compose file; agent compose attaches to external networks; no Postgres in an agent repository |
| `GLOSSARY.md` | **Platform**, **Checkpoint**, **Recovery mode**, **Ledger**, **Lineage ID**, **Ingress gateway**, **Delivery worker** (applied). **Adapter** and **Connector** (§0.3) are used in this document only |
| `data-store-requirements.md` | R20: "backed up with at most a brief, bounded pause per agent (all agents captured in one fleet pause), restores to checkpoints or fleet PITR"; topology: "one platform serves every agent in a deployment" |
| `operations.md` | Applied: §2.2 the migration role names; §3.6 credential and event tables live in `ao_control`, revocation cache by polling not `LISTEN/NOTIFY`; §3.2 names (`data.ao.internal`); §7 closed by this document; R-B5 extended with `delivery` receipts and the `spend` mark |
| `roadmap.md` | The platform core (control database, one service, PgBouncer, `ao deploy` provisioning, ledger) is needed by M1; backup, restore, erasure coordination and the load test belong to operations hardening (M7) |

### 10.2 Interfaces required from other designs

| From | Needed | Used in |
|---|---|---|
| Execution (§1.4) | `quiesce{timeout, mode: drain \| freeze}`; `freeze` stops tool processes with `SIGSTOP` and resumes with `SIGCONT`, so a 30-minute tool call does not make the pause exceed its budget (FB2-07). Without it the checkpoint is `crash-consistent` for slots with running calls | §5.2 |
| Execution (§5.5) | `ao work unblock <id> --accept-restored-workspace`; restore tooling that assigns a new `workspace_id` and records the mapping | §5.6 |
| Execution (§4.7) | Maintenance Work-item kinds `erasure`, `erase_by_lineage`, `workspace_sweep`, `archive_rewrite` | §6.2 |
| Memory (MEM-9, MEM-11.1) | The erasure job entry points, the restore checks | §5.6, §6 |
| Operations (§6) | The alert rules of §2.7 rendered by `ao deploy` | §2.7 |
| Trust and egress (§5, §9.1) | The broker and its listener audience `broker` on `ao-internal`, the per-slot and per-agent networks of §1.3, and the broker's authorise, log and binding calls on the internal API; approval consumption is checked by the data service when the broker presents a call | §1.3, §3.1 |

### 10.3 Roadmap note

M1 (the walking skeleton with n8n) needs a provisioned database and a service, and M3 (always-on) needs registered schedules (FB2-19). The platform core must therefore land with M1, as `ao deploy`'s database step does (operations §8.3). The gateway can start as a thin reverse proxy with the declarative auth half and grow adapters; the delivery worker lands with the outbox (M2), and until then the walking skeleton reads Results with `GET /v1/results/{correlation_id}`. Connectors, if a factory source needs one, land with the factory slice (M5).

---

## 11. Findings closed

| ID | Condition or finding | Section |
|---|---|---|
| Topology A | One service, database per agent, PgBouncer, allocation, quota, monitoring; fleet-wide backup; per-agent logical restore | §1, §2, §5 |
| CX2-05, FB2-09 | Connection allocation, aggregate admission, per-agent byte quotas (what Postgres can and cannot enforce), WAL and disk headroom, maintenance scheduling, ownership, alerts, abusive-agent test | §1.2, §2, P6, P7, P12 |
| FB2-06 | Separate listeners and networks per audience; authenticated Channel ingress; the service holding database credentials is not the public surface; a named delivery worker | §3 |
| CX2-04 | Backup unit equals the recovery unit: fleet checkpoints, per-agent logical export, scratch extraction, capacity and bounds stated | §5.1 to §5.10 |
| CX2-01 | Fail-closed recovery mode covering schedules, intake, delivery, spending, not only unfinished Runs; receipts reconciled before reopening | §5.5, §5.6, P10 |
| FB2-07 | Per-agent restore on a shared cluster; PITR; dedup keys and fire records outside the DB; post-restore reconciliation report; the pause does not copy the database | §5.2 to §5.9 |
| CX-04 (conditions) | Writers quiesced through both captures; blob manifest pinned until the backup completes; independently durable ledger; erasure replay durable and idempotent | §5.2, §5.4, §5.11 |
| FB-16 (conditions) | Restatement of R20; restores only at checkpoints (or fleet PITR); the outside ledger replays all security state; write order and failure handling | §5.1, §5.4, §5.11 |
| CX-19, FB-14 (conditions) | Token bound to credential or revocation generation, per request; immediate revocation; the service mints the incarnation; TLS; explicit support policy; ownership by full upload | §4.3 |
| CX-08, FB-14 (RLS parts) | Identity bound to the right agent database; routing never crosses databases, enforced in four layers and tested | §4.5, §4.6 |
| FB2-05 | One service routing by credential instead of 20; delete RLS between agents and `agent_id` columns; per-agent roles | §1, §4.6 |
| FB2-15 (platform part) | Individual operator principals; service credentials with scoped roles that can never approve | §4.2 |
| FB2-21 | Server-side Application plugins dropped; scoped document store | §7 |
| CX2-08, FB2-20 (platform part) | Erasure complete inside the platform; hashed ledger keys; archives rewritten in bounded time; workspace sweep; lineage cascade; callbacks; boundary documented | §6 |
| FB-25 (platform part) | Schedules claimed by any replica with `SKIP LOCKED`; no advisory-lock leader behind the pooler | §1.5 (T3), §1.6 |
| FB-13 (data-service parts) | The service is stateless; replica prerequisites stated | §1.6 |
| FB2-26, CX-17 (naming) | TLS names and certificates for one service, the gateway and the pooler | §4.3 |
| Operations R-B1 to R-B7, R-G1 to R-G9 | Each requirement is met or its remainder named | §2, §5 |
| Inbound Channels (adapters, connectors) | Webhook-style adapters in the gateway; polling connectors; no inbound port and no Channel adapter in the Harness; delivery formats as data templates | §3, P20 to P23 |

---

## 12. Open

| Item | Depends on | What is left |
|---|---|---|
| Raising an orchestrator or connector ceiling above `external` | The operator's choice per flow (trust-and-egress.md §4.2, §4.6) | §3.4's table fixes where a ceiling is applied and that it only lowers; the values are the operator's |
| Adapter and connector catalogue beyond the built-ins | Product need | The built-ins are the generic signed webhook, GitHub and Slack; any other source is a container using the Trigger API (§3.2) |
| Ledger with more than one data-service replica | Replica count (not decided) | One writer per segment with merged sequence, or one owning replica; the service runs with one replica until decided |
| Backup tool | M7 (operations hardening) | Raw `pg_basebackup` and scripts, pgBackRest, WAL-G or Barman Cloud; the requirements are fixed (§5.3) |
| Atomic workspace snapshots on Docker `local` volumes; runner `freeze` mode | Execution design (§10.2; [execution.md §11.2](execution.md#112-still-open)) | The supported Compose storage layout may have to require a snapshot-capable volume; measured by P8 |
| HNSW rebuild time at 1M vectors and the per-agent import RTO | Measurement | A target, not a number (§5.10) |
| Per-agent Pooler versus self-managed PgBouncer under CloudNativePG; tablespace-per-agent profile on Kubernetes | Kubernetes milestone | Both keep the allocation; untested |
| Erasure outside the platform (orchestrator stores, recipients) | Cooperation of the orchestrator | The callback contract is defined; whether n8n or Kestra integrations are shipped is not decided |
| Postgres major version | TD-2; [operations.md §2.9](operations.md#29-extensions-and-the-postgres-version) | pgmq is gone, and pgvector 1.0.0 is available for PostgreSQL 18 and 19 on CloudNativePG, so neither decides the major version: it is chosen on its own merits. Links here are to PostgreSQL 18 |
| High availability of PgBouncer and Postgres | Kubernetes milestone | Compose has single instances; CloudNativePG gives replicas and failover, not defined here |
| Gateway authentication of operator principals (identity provider) | Operator identity (decided in principle: individual principals) | The provider (`ao login` token or an external IdP) and two-person rules for `recovery open` and `erase` |
| Capacity numbers | Load test | §0.4 is arithmetic; defaults are proposals |
