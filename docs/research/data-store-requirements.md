# Data store requirements

What an always-on agent must store, and the properties each piece of state needs. This document deliberately names no technology. Terms are defined in [GLOSSARY.md](../../GLOSSARY.md); prior art is in [data-store-prior-art.md](data-store-prior-art.md).

Status: requirements agreed one item at a time. The specs in [docs/design/](../design/) hold the designs that meet them; outcome recorded at the end.

## State inventory

### 1. Work items and queue

Pending, active, parked, done and failed **Work items**. Each records its priority, ingress envelope (credential, `trust_ingress`, provenance), correlation ID, owner Incarnation and epoch, crash count and config version.

| Property | Requirement |
|---|---|
| Durability | **Must** survive any crash. A lost Work item is lost work, and nobody notices. |
| Atomicity | **Must** be atomic: (a) taking the next item under an epoch, marking it active and linking its Run; (b) accepting a Trigger and binding its correlation ID; (c) the terminal transition together with its Result and outbox rows. |
| Access | Take the next item (Session heads, priority class and arrival order, per-source caps); look up by ID or correlation ID; list by status. |
| Volume | Small: up to about 500 per agent per day (bursts of 10 Triggers a second), each about 1–5 KB; at most 4 active per agent. |
| Retention | Active, parked and blocked items are kept until resolved; done and failed items are kept for 90 days, then pruned. A correlation ID stays bound after its data is purged. |
| Concurrency | One Harness process per agent with up to 4 concurrent Runs; ownership is an Incarnation and every run-scoped write carries its epoch (fencing). |
| Latency | Under 10 ms. It is on the intake path, not the model path. |
| Query | Join to the Trigger, Run and Outcome to answer "why did this run?" |
| Security | The payload may contain untrusted content and personal data, so it **must** be deletable when a person's data must be removed, including copies found through the subject index and the complete scan. |

### 2. Session logs

The append-only history of every message, model response, tool call, tool result and Context-policy event (compaction summaries, handoff notes), with token usage.

| Property | Requirement |
|---|---|
| Durability | **Must** be durable: resuming a Run rebuilds from the log (ADR-0007). Each entry is committed before the next model call. |
| Atomicity | Each entry is appended atomically. Appending a tool result and completing its journal record happen as one step. |
| Access | Append; read a whole Session in order; read the latest N entries; look up a Session by its thread key. |
| Volume | The largest item, dominated by tool results. Illustrative: 50–500 KB per Run, roughly 11–113 GB a year per agent at 500 Runs a day. Large tool results go to separate blob storage and are referenced from the log. |
| Retention | Session text is kept indefinitely as evidence for **Memory** ([ADR-0011](../adr/0011-memory-architecture.md)) and stays hot in unpartitioned tables; archival is Later. Entries are never updated, with one audited exception: an operator redaction replaces or removes one entry to honour an erasure. Whole Sessions are removed only by a deliberate deletion or erasure, never entries from the middle. |
| Concurrency | Up to 4 concurrent Runs per agent, one per Session; later, parallel **Sub-runs** write their own Sessions. |
| Latency | Appends under 10 ms (every turn); rebuilding a Context happens once per Run. |
| Query | Inspect and replay a Run; usage and cost totals; full-text search (**should**; keyword search over indexed chunks for `search_sessions`). |
| Security | The most sensitive item (file contents, possibly secrets, personal data). Every entry carries provenance and a **Trust level**. Secrets are scrubbed before the model sees content and before storage. **Must** be deletable per person or per Session; volume encryption, plus TLS on every connection that crosses a host boundary. |

### 3. Tool-call journal

A "started" record and a "completed" record for every tool call with side effects (ADR-0007): idempotency key, tool name, argument hash, **Effect class**, result reference or error, and status (started, completed, unknown). The broker writes an independent effect-trail row before it forwards a state-changing request, so effects that a `bash` call caused are still recognised.

| Property | Requirement |
|---|---|
| Durability | **Must** be on disk *before* the side effect happens; a lost record means a duplicate action after a crash. |
| Atomicity | **Must** write the "completed" record and the Session entry for the tool result as one step. |
| Access | Write before and after each call; on startup, find "started" records without a "completed"; look up by idempotency key. |
| Volume | Small: one row per side-effecting call. The result is a reference to the Session entry, not a copy. |
| Retention | Same as its Session; part of the audit trail of what the agent did to the outside world. |
| Concurrency | Several Runs per agent, plus the broker writing the effect trail. |
| Latency | A synchronous write before each external call; milliseconds are acceptable. |
| Query | Every external action in a time range, grouped by Effect class. |
| Security | Stores only an argument hash; the arguments themselves live in the Session. |

### 4. Human requests, Parked runs and approval audit

**Human requests** (kind `approval` or `question`, the parked Run, the effect identity and the operation digest covered, expiry, default, state), their answers (the individual principal, decision, text, time), Permits, and an audit log of every decision.

| Property | Requirement |
|---|---|
| Durability | **Must** be durable; a Run can stay parked for days across restarts. |
| Atomicity | **Must** consume each request exactly once: one step checks it is still open, records the answer, writes the audit entry and makes the parked Run resumable. |
| Access | List open requests; look up by ID; scan by expiry time. |
| Volume | Tiny: a handful to hundreds per day. |
| Retention | The audit log is append-only and kept 1 year by default; requests follow Work item retention. |
| Concurrency | One writer, but answers race against expiry, so exactly-once consumption is essential. |
| Latency | Not critical. |
| Query | Who approved what and when; time to answer; requests that expired. |
| Security | The audit log is append-only; tamper-evidence is provided by the ledger (M5) outside the database, the only hash-chained record, not by chains inside the database. Approver identities are personal data. Service credentials never produce an approval. After a restore questions are held and every open or answered approval is invalidated. |

### 5. Objectives

Statement, status, `done_when` check, JSON progress checklist, review schedule and config version, plus a history of completion proposals and check results.

| Property | Requirement |
|---|---|
| Durability | **Must** be durable; Objectives span weeks or months. |
| Atomicity | Checklist updates are atomic and versioned (checked against the version they were based on), so parallel Sub-runs cannot overwrite each other. |
| Access | List active Objectives on every Run; look up by ID; read checklist history. |
| Volume | Tiny: tens of Objectives, a few KB to MB of history each. |
| Retention | Kept indefinitely while active; done Objectives are archived, never deleted. |
| Source of truth | Both agent.yaml and Objectives added at runtime. `pukumahi deploy` reconciles the store with agent.yaml: new ones added, changed ones updated with progress kept, removed ones archived. An Objective created by the runtime needs operator approval and may then carry a review schedule (the one schedule source besides agent.yaml); checklist entries record the writer's trust and low-trust entries are labelled with it, not hidden and not held. |
| Query | Progress over time; contributing Runs; spend per Objective. |
| Security | Low sensitivity; progress notes may quote Session content. |

### 6. Schedule bookkeeping and Budget spend ledger

For each schedule: when it last fired, when it fires next, its failure streak, and whether it is paused (a row keyed by its logical ID with an `enabled` flag; restore and import clear `enabled`, registration sets it, and the runtime state survives; definitions come from `agent.yaml` and, as the one exception, from the review schedule of an approved Objective). The spend ledger has one row per model or embedding attempt, charged when it settles: tokens in, out and cached, cost in USD, model, price version, and links to Run, Objective and schedule. A full manifest of the references behind each attempt lets `pukumahi inspect` show what was sent and received.

| Property | Requirement |
|---|---|
| Durability | **Must** be durable; losing "last fired" causes missed or duplicate runs, and losing spend lets a Run overspend after a restart. |
| Atomicity | **Must** record a firing and create its Work item in one step; each model call is charged in the same step as its model-call Session entry. |
| Access | Find due schedules; the Run's total spend before every call, so the total must be cheap (a running total or an indexed sum). A daily cap is Later. |
| Volume | Spend ledger: about 10,000 attempts a day per agent plus retries, about 200 bytes each. |
| Retention | Attempt rows are kept with their Session, with no purge or rollup; schedule state lasts as long as its schedule. |
| Query | Cost per day, Objective, schedule, model and Trust level; cache-hit rate over time. |
| Time | All times stored in UTC; each schedule carries its own time zone for evaluating cron, including daylight-saving changes. |

### 7. Intake and delivery bookkeeping

Rate-limit counters; one **Result** per Work item (the **Outcome**, typed fields, artefact references) plus a delivery outbox (one record per callback delivery, with retries, claimed by the broker's delivery module); correlation bindings; config versions (a hash mapped to a snapshot of agent.yaml, prompts and tool definitions).

| Property | Requirement |
|---|---|
| Durability | Correlation bindings **must** survive restarts for as long as their Result is kept; rate-limit counters may be lost; the outbox **must** be durable. |
| Atomicity | **Must** follow the outbox pattern: the Result and its delivery records commit with the Work item's terminal transition, and delivery happens afterwards with retries, at least once. After a disaster restore, Triggers from the last restore interval may run twice; the correlation ID every Trigger carries binds a resubmission to one Result. |
| Access | Look up a correlation binding; take pending deliveries; look up a config by hash. |
| Volume | Small; config snapshots only when the config changes. |
| Retention | Rate-limit counters expire with their window; delivery records follow Work item retention (90 days); a Result is kept with its correlation binding; a config snapshot is kept while referenced, and for at least 1 year. |

### 8. Workspace and blobs

The workspace has persistent **areas** (declared per agent and instantiated as one private copy per slot, for example a long-lived clone) and per-Run **scratch**; tools see them only inside tool-runner slots. Blobs are large tool results, attachments and artefacts that Sessions and Results point to, stored by content hash.

| Property | Requirement |
|---|---|
| Durability | Areas survive restarts but are not transactional; the journal's "unknown" state covers half-finished writes. Scratch lives in the slot volume and is deleted when the Run ends. Blobs **must** be flushed to disk before the Session entry that refers to them is committed. |
| Access | Areas and scratch: real directories that subprocesses use through the ordinary filesystem, private to the slot. Blobs: write once, read by hash. |
| Volume | Workspace: quotas per area, per scratch and per agent (120 GiB by default). Blobs: likely larger than the Session logs; a quota per agent. |
| Retention | Areas: managed by the Application and the agent, never pruned by the Harness; an area copy over its quota is reset; provenance comes from the Run bindings and journal records. Blobs: expire after 90 days unless cited by Memory; garbage-collected once nothing refers to them. |
| Backup | Blobs are copied continuously; workspaces are not backed up. After a restore, persistent areas are wiped and re-created (re-clone). Blobs written in the last copy interval may be missing; the restore reports them. |
| Security | **Must** keep the state store, blobs and credentials outside the workspace, where tools cannot reach them. Erasure resets every area copy on every agent of the platform (areas cannot be scanned) and waits until every Run that was non-terminal when the area resets were created has ended, which deletes its scratch, so no scan of workspace files is needed. |

### 9. Memory

**Facts**, **Observations** (with their superseded versions), **Entities**, embeddings, **Run notes**, the links from Memory to its source Session entries, scopes, trust, tombstones, the subject index and decision log, and the maintenance jobs (rows owned by an Incarnation) ([ADR-0011](../adr/0011-memory-architecture.md), [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)).

| Property | Requirement |
|---|---|
| Durability | **Must** be durable, though it can be rebuilt from Sessions; losing it costs extraction money, not truth. |
| Atomicity | **Must** write a Fact together with its source links, scope and Trust level. **Must** apply a deletion cascade (Facts, Observations and their old versions, embeddings, entity links, chunks, blobs, audit record) as one step, with tombstones keyed on source and subject so re-derivation does not bring data back. |
| Access | Keyword search (BM25 through a Postgres extension); vector similarity search (one embedding model per agent); filters by scope, kind and Trust level; reciprocal rank fusion across the channels shipped; following links from Memory back to its sources. Graph traversal over Entities and Facts and time-range queries on both time axes are Later. |
| Volume | Facts grow with Runs (illustrative: 1–20 per Run, 3–60 MB a day per agent); embeddings dominate size (about 6 KB per vector at 1,536 floats). At most 250,000 active Facts per agent; older ones are retired from retrieval, not deleted. |
| Retention | Kept indefinitely; removed only by a deletion cascade. Superseded Observations are kept for audit unless purged by deletion. |
| Concurrency | Maintenance jobs are rows owned by an Incarnation, with one writer per scope, and run alongside Runs; Observation updates are versioned. |
| Latency | Building the briefing must take under about 200 ms before a Run starts; recall within a Run is under 1 s. |
| Security | Everything a Run writes is `external`, labelled with its trust and shown quoted as data; `operator` items come only from the operator surface. Items held for deletion reasons are never returned. Scope filters **must** be enforced by the store query and re-checked at hydration, not only after it. |

### 10. Platform control state and the ledger

The agent registry, credentials and their generations, operator principals, quotas, heavy-job slots, the erasure job table and each agent's opaque result-cursor generation token live in the control database. Restore detection compares the Postgres timeline internally against the platform's recorded baseline. The ledger (M5), outside every database, holds only erasure and security records (revocations, retirements), kept there so that erasures are re-applied after a restore.

| Property | Requirement |
|---|---|
| Durability | The control database is backed up with the cluster. The ledger **must** be independently durable (its own volume, shipped to the backup target) and written before the action it records returns. |
| Atomicity | A revocation or erasure is in the ledger before it takes effect; replay after a restore is idempotent. |
| Volume | Tiny: erasure and security events only. |
| Retention | Indefinitely (small and hashed). |
| Security | **Must** hold no content: IDs, hashed subject keys and counters only. Hash-chained. |

**Retention, settled.** Application documents (a per-agent document store) are Later and have no state here. Session text is kept indefinitely as evidence (item 2, changed from 90 days). Blobs expire after 90 days unless Memory cites them (item 8). Finished Work items still expire after 90 days (item 1).

## Cross-cutting requirements

These apply to the store as a whole. The R-numbers refer to [data-store-prior-art.md](data-store-prior-art.md#requirement-candidates).

| # | Requirement | Level |
|---|---|---|
| R13 | Several writers (concurrent Runs of one agent, and many agents on one server) coordinate safely: Work items are claimed under epochs and fencing by an owning Incarnation, and shared objects use versioned updates. Replaces the single-writer requirement ([ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md)) | Must |
| R16 | The schema is versioned and migrated forward, expand-only with an additive API until the first contract migration, with N and N-1 versions of the service and Harness both supported and the previous version recoverable | Must |
| R20 | All durable state can be backed up without pausing any agent (base backups, a continuous WAL archive and continuous blob copy), and restored to a point in time, with a tested restore and a ledger (M5) that re-applies erasures and security records. After a restore every item that had started is blocked for operator review (queued items stay queued), questions are held and every open or answered approval is invalidated. Restoring one agent is a logical export and import that replays the agent's whole ledger and restores the same agent on the same platform only, into a new database. Deleted data stays in backups until they expire (30 days by default) | Must |
| R3 | Each entry has a fixed type and timestamp plus a flexible JSON body; entries of unknown types are kept, not rejected | Should |
| R21 | Growth is measured per kind of data and per agent against a byte quota, and old Sessions are compressed (separate from Context compaction); archival is Later | Should |
| R22 | High-volume diagnostic writes do not share the write path with Session, journal and queue writes | Should |
| R23 | Status pages, the CLI and `pukumahi inspect` can read while the agent writes | Should |
| R24 | One set of conformance tests runs against the storage implementation behind each seam (Postgres; the `BlobStore` filesystem and, later, S3-compatible implementations) | Should |
| R28 | A Session can be exported to a documented, human-readable line format, and imported for test fixtures | Should |
| R29 | Erasure is complete inside the platform: the subject index and a complete scan of every agent, repeated in operator-reviewed passes until a review closes with no confirmed hit; confirmed content is revoked at once and purged from live stores and derived copies, and every area copy on every agent is reset; the boundary outside is documented | Must |
| R30 | One agent cannot take the others down: per-agent connection allocation, byte quota, write rate and heavy-job slots | Must |

## Scale and topology

- **Design target: a team-tier factory.** Per agent: up to 500 Runs and about 10,000 model calls a day, 4 concurrent Runs, bursts of 10 Triggers a second. Up to 20 agents per platform. Session text grows 11–113 GB a year per agent, 0.2–2.3 TB a year for 20 agents ([ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md), [data-platform §0.4](../design/data-platform.md)).
- **Topology.** One platform serves every agent in a deployment: one data service routing by agent credential, one Postgres with a database per agent, bounded connection pools per agent. Dev and testing use the same platform with one agent. No storage is re-implemented per agent ([ADR-0018](../adr/0018-one-data-platform-per-factory.md)).
- **Deployment.** Docker now; Kubernetes with CloudNativePG later; runtime environments may become Kata microVMs. The platform **must** run unchanged across all of these.
- **Growth.** Storage compression (R21) is required, since Session text is kept indefinitely; archival is Later.

## Outcome

Options scored against these requirements, with a minimal stack as a constraint:

| Option | Result |
|---|---|
| PostgreSQL + pgvector, queues as rows claimed under epochs, keyword search with `pg_textsearch`, blobs on disk or S3 | **Chosen** ([ADR-0012](../adr/0012-data-engine-postgres-pgvector.md)): one service meets every requirement, including several writers, transactional work claims and the keyword and semantic memory search channels (graph and time are Later). pgmq was dropped; Postgres built-in full-text ranking is the fallback for keyword search |
| SQLite (+ FTS5, sqlite-vec) | Rejected: one writer on one host; cannot be shared by a fleet |
| SQLite for dev, Postgres later | Rejected: two implementations of every port |
| libSQL/Turso | Rejected: a smaller, single-vendor ecosystem with no gain over Postgres |
| Postgres plus a broker, vector store and graph database | Rejected for now: three or four services; each can be added later as an adapter |

The data layer is its own boundary, the platform of [ADR-0018](../adr/0018-one-data-platform-per-factory.md), reached only through its listeners, with zero trust and least privilege by default.
