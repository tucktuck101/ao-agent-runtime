# Data store requirements

What an always-on agent must store, and the properties each piece of state needs. This document deliberately names no technology. Terms are defined in [GLOSSARY.md](../../GLOSSARY.md); prior art is in [data-store-prior-art.md](data-store-prior-art.md).

Status: requirements agreed one item at a time; outcome recorded at the end.

## State inventory

### 1. Work items and queue

Pending, active, parked, done and failed **Work items**. Each records its priority, delivery mode, provenance and **Trust level**, dedup key, crash count and config version.

| Property | Requirement |
|---|---|
| Durability | **Must** survive any crash. A lost Work item is lost work, and nobody notices. |
| Atomicity | **Must** be atomic: (a) taking the next item, marking it active and linking its Run; (b) accepting a Trigger and checking its dedup key. |
| Access | Take the next item by priority, then age; look up by ID; list by status. |
| Volume | Small: hundreds to thousands per day, each about 1–5 KB; few active at any moment. |
| Retention | Active and parked items are kept until resolved; done and failed items are kept for 90 days, then pruned. |
| Concurrency | One writer process. |
| Latency | Under 10 ms. It is on the intake path, not the model path. |
| Query | Join to the Trigger, Run and Outcome to answer "why did this run?" |
| Security | The payload may contain untrusted content and personal data, so it **must** be deletable when a person's data must be removed. |

### 2. Session logs

The append-only history of every message, model response, tool call, tool result and Context-policy event (compaction summaries, handoff notes), with token usage.

| Property | Requirement |
|---|---|
| Durability | **Must** be durable: resuming a Run rebuilds from the log (ADR-0007). Each entry is committed before the next model call. |
| Atomicity | Each entry is appended atomically. Appending a tool result and completing its journal record happen as one step. |
| Access | Append; read a whole Session in order; read the latest N entries; look up a Session by its thread key. |
| Volume | The largest item, dominated by tool results. Illustrative: 50–500 KB per Run, roughly 10–100 GB a year at 500 Runs a day. Large tool results go to separate blob storage and are referenced from the log. |
| Retention | Session text is kept indefinitely as evidence for **Memory** ([ADR-0011](../adr/0011-memory-architecture.md)). Whole Sessions are removed only by a deliberate deletion, never entries from the middle. |
| Concurrency | One writer process; later, parallel **Sub-runs** write their own Sessions. |
| Latency | Appends under 10 ms (every turn); rebuilding a Context happens once per Run. |
| Query | Inspect and replay a Run; usage and cost totals; full-text search (**should**). |
| Security | The most sensitive item (file contents, possibly secrets, personal data). **Must** be deletable per person or per Session; **should** support encryption when stored. |

### 3. Tool-call journal

A "started" record and a "completed" record for every tool call with side effects (ADR-0007): idempotency key, tool name, argument hash, **Effect class**, result reference or error, and status (started, completed, unknown).

| Property | Requirement |
|---|---|
| Durability | **Must** be on disk *before* the side effect happens; a lost record means a duplicate action after a crash. |
| Atomicity | **Must** write the "completed" record and the Session entry for the tool result as one step. |
| Access | Write before and after each call; on startup, find "started" records without a "completed"; look up by idempotency key. |
| Volume | Small: one row per side-effecting call. The result is a reference to the Session entry, not a copy. |
| Retention | Same as its Session; part of the audit trail of what the agent did to the outside world. |
| Concurrency | One writer process. |
| Latency | A synchronous write before each external call; milliseconds are acceptable. |
| Query | Every external action in a time range, grouped by Effect class. |
| Security | Stores only an argument hash; the arguments themselves live in the Session. |

### 4. Human requests, Parked runs and approval audit

**Human requests** (kind, the parked Run, the tool-call hash covered, expiry, default, state), their answers (approver, decision, text, time), and an audit log of every decision.

| Property | Requirement |
|---|---|
| Durability | **Must** be durable; a Run can stay parked for days across restarts. |
| Atomicity | **Must** consume each request exactly once: one step checks it is still open, records the answer, writes the audit entry and queues the resuming Work item. |
| Access | List open requests; look up by ID; scan by expiry time. |
| Volume | Tiny: a handful to hundreds per day. |
| Retention | The audit log is append-only and kept 1 year by default; requests follow Work item retention. |
| Concurrency | One writer, but answers from Channels race against expiry, so exactly-once consumption is essential. |
| Latency | Not critical. |
| Query | Who approved what and when; time to answer; requests that expired. |
| Security | The audit log **should** be tamper-evident (hash-chained); approver identities are personal data. |

### 5. Objectives

Statement, status, `done_when` check, JSON progress checklist, review schedule and config version, plus a history of completion proposals and check results.

| Property | Requirement |
|---|---|
| Durability | **Must** be durable; Objectives span weeks or months. |
| Atomicity | Checklist updates are atomic and versioned (checked against the version they were based on), so parallel Sub-runs cannot overwrite each other. |
| Access | List active Objectives on every Run; look up by ID; read checklist history. |
| Volume | Tiny: tens of Objectives, a few KB to MB of history each. |
| Retention | Kept indefinitely while active; done Objectives are archived, never deleted. |
| Source of truth | Both agent.yaml and Objectives added at runtime. On startup the store is reconciled with agent.yaml: new ones added, changed ones updated with progress kept, removed ones archived. |
| Query | Progress over time; contributing Runs; spend per Objective. |
| Security | Low sensitivity; progress notes may quote Session content. |

### 6. Schedule bookkeeping and Budget spend ledger

For each schedule: when it last fired, when it fires next, its failure streak, and whether it is paused (definitions live in agent.yaml and Extensions). The spend ledger has one row per model call: tokens in, out and cached, cost in USD, model, and links to Run, Objective and schedule.

| Property | Requirement |
|---|---|
| Durability | **Must** be durable; losing "last fired" causes missed or duplicate runs, and losing spend lets the agent overspend after a restart. |
| Atomicity | **Must** record a firing and create its Work item in one step; each spend row is written in the same step as its model-call Session entry. |
| Access | Find due schedules; total today's spend by agent, Objective and schedule before every model call, so totals must be cheap (a running total or an indexed sum). |
| Volume | Spend ledger: thousands of rows a day, about 200 bytes each. |
| Retention | Spend rows kept 1 year, rolled up into daily totals after 90 days; schedule state lasts as long as its schedule. |
| Query | Cost per day, Objective, schedule, model and Trust level; cache-hit rate over time. |
| Time | All times stored in UTC; each schedule carries its own time zone for evaluating cron, including daylight-saving changes. |

### 7. Intake and delivery bookkeeping

Dedup and coalescing keys with rate-limit counters; Run **Outcomes** plus a delivery outbox (one record per Channel delivery, with retries and digest accumulation); config versions (a hash mapped to a snapshot of agent.yaml, prompts and tool definitions).

| Property | Requirement |
|---|---|
| Durability | Dedup keys **must** survive restarts for their window (24 h by default); rate-limit counters may be lost; the outbox **must** be durable. |
| Atomicity | **Must** follow the outbox pattern: the Outcome and its delivery records commit with the Run's completion, and delivery happens afterwards with retries. |
| Access | Look up a key with expiry; take pending deliveries; look up a config by hash. |
| Volume | Small apart from bursts of dedup keys; config snapshots only when the config changes. |
| Retention | Keys expire with their window; delivery records follow Work item retention (90 days); a config snapshot is kept while referenced, and for at least 1 year. |

### 8. Workspace and blobs

The workspace is the confined directory where tools read and write the agent's working files. Blobs are large tool results and attachments that Sessions point to, stored by content hash.

| Property | Requirement |
|---|---|
| Durability | The workspace survives restarts but is not transactional; the journal's "unknown" state covers half-finished writes. Blobs **must** be flushed to disk before the Session entry that refers to them is committed. |
| Access | Workspace: a real directory that subprocesses use through the ordinary filesystem. Blobs: write once, read by hash. |
| Volume | Workspace: as large as the Application makes it, with a size quota. Blobs: likely larger than the Session logs. |
| Retention | Workspace: managed by the Application and the agent, never pruned by the Harness. Blobs: expire after 90 days unless cited by Memory; garbage-collected once nothing refers to them. |
| Backup | Back up the Data layer first, then the workspace; on restore, the tool-call journal reconciles any divergence (unconfirmed actions are marked unknown). Separate containers cannot snapshot at the same moment, so this replaces the earlier simultaneous-snapshot requirement. |
| Security | **Must** keep the state store, blobs and credentials outside the workspace, where tools cannot reach them. |

### 9. Memory

**Facts**, **Observations** (with their superseded versions), **Entities**, embeddings, **Run notes**, the links from Memory to its source Session entries, quarantine state, and the maintenance job queue ([ADR-0011](../adr/0011-memory-architecture.md), [ADR-0010](../adr/0010-memory-inherits-trust-external-quarantined.md)).

| Property | Requirement |
|---|---|
| Durability | **Must** be durable, though it can be rebuilt from Sessions; losing it costs extraction money, not truth. |
| Atomicity | **Must** write a Fact together with its source links, scope and Trust level. **Must** apply a deletion cascade (Facts, Observations and their old versions, embeddings, entity links, blobs, audit record) as one step. |
| Access | Keyword search; vector similarity search (with the embedding model recorded per vector); graph traversal over Entities and Facts; time-range queries on both time axes; filters by scope, kind and Trust level; reciprocal rank fusion across channels; following links from Memory back to its sources. |
| Volume | Facts grow with Runs (illustrative: 1–20 per Run); embeddings dominate size (about 6 KB per vector at 1,536 floats). |
| Retention | Kept indefinitely; removed only by a deletion cascade. Superseded Observations are kept for audit unless purged by deletion. |
| Concurrency | Maintenance jobs are leased and run alongside Runs, possibly on several agents (ADR-0015 (replacing ADR-0009)); Observation updates are versioned. |
| Latency | Building the briefing must take under about 200 ms before a Run starts; recall within a Run is under 1 s. |
| Security | Quarantined Memories **must** never be returned to a Run until promoted; scope filters **must** be enforced by the store query, not after it. |

**Retention, settled.** Session text is kept indefinitely as evidence (item 2, changed from 90 days). Blobs expire after 90 days unless Memory cites them (item 8). Finished Work items still expire after 90 days (item 1).

## Cross-cutting requirements

These apply to the store as a whole. The R-numbers refer to [data-store-prior-art.md](data-store-prior-art.md#requirement-candidates).

| # | Requirement | Level |
|---|---|---|
| R13 | Several writers (concurrent Runs and agents in a fleet) coordinate safely: Work items are claimed under leases with owner tokens, and shared objects use versioned updates. Replaces the single-writer requirement ([ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md)) | Must |
| R16 | The schema is versioned and migrated forward on open, atomically, with the previous version recoverable | Must |
| R20 | All durable state can be backed up as one consistent unit while the agent runs, with a tested restore. Deleted data stays in backups until they expire (30 days by default) | Must |
| R3 | Each entry has a fixed type and timestamp plus a flexible JSON body; entries of unknown types are kept, not rejected | Should |
| R21 | Growth is measured per kind of data, and old Sessions are compressed or archived (separate from Context compaction) | Should |
| R22 | High-volume diagnostic writes do not share the write path with Session, journal and queue writes | Should |
| R23 | Status pages, the CLI and viewers can read while the agent writes | Should |
| R24 | One set of conformance tests runs against every storage backend | Should |
| R28 | A Session can be exported to a documented, human-readable line format, and imported for test fixtures | Should |

## Scale and topology

- **Design target: heavy automation.** 10k+ Runs and 200k+ model calls a day, peaks of about 500 incoming Triggers a second, and raw history in the terabytes per year if nothing is pruned. The load can come from one agent running concurrent Runs or from a fleet sharing a store ([ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md)).
- **Topology.** One data layer shared by every agent in a deployment is a **must**; dev and testing use the same data layer with one agent. No storage is re-implemented per agent.
- **Deployment.** Docker now; Kubernetes with CloudNativePG later; runtime environments may become Kata microVMs. The data layer **must** run unchanged across all of these.
- **Growth.** At this scale, storage compression and archiving (R21) are effectively required, since Session text is kept indefinitely.

## Outcome

Options scored against these requirements, with a minimal stack as a constraint:

| Option | Result |
|---|---|
| PostgreSQL + pgvector, pgmq for queues, blobs on disk or S3 | **Chosen** ([ADR-0012](../adr/0012-data-engine-postgres-pgvector-pgmq.md)): one service meets every requirement, including several writers, transactional queues and all four memory search channels |
| SQLite (+ FTS5, sqlite-vec) | Rejected: one writer on one host; cannot be shared by a fleet |
| SQLite for dev, Postgres later | Rejected: two implementations of every port |
| libSQL/Turso | Rejected: a smaller, single-vendor ecosystem with no gain over Postgres |
| Postgres plus a broker, vector store and graph database | Rejected for now: three or four services; each can be added later as an adapter |

The data layer is its own boundary, reached only through the data service, with zero trust and least privilege by default ([ADR-0013](../adr/0013-data-layer-boundary-zero-trust.md)).
