# Data engine: PostgreSQL with pgvector, behind ports

All durable state lives in one engine designed to grow with the project: Docker now, Kubernetes with CloudNativePG later, possibly Kata microVMs for agents. The engine is PostgreSQL with pgvector, plus `pg_trgm`, which ships with Postgres. It covers Sessions, the Work-item queue, the journal, audit, the ledger and Memory (keyword search, vector search, graph traversal through recursive queries, time ranges). Keyword search is BM25 computed in SQL, with no search extension. Blobs live in a content-addressed store: a directory now, S3-compatible object storage later. There is no message-queue product: Work items, maintenance jobs and deliveries are rows in our own tables, claimed with `SKIP LOCKED` in the same transaction as the state they belong to. The pgmq extension the first version of this ADR chose is removed. One Postgres server holds a database per agent (ADR-0018).

The engine exposes typed ports (`SessionStore`, `WorkQueue`, `EventBus`, `Journal`, `MemoryStore`, `BlobStore`, `Audit`, `Ledger`). Adapters register through entry points and must pass a shared conformance suite run against real Postgres. Migrations are engine-owned and forward-only; Applications add their own schemas, never altering Harness tables. The engine stays within CloudNativePG's supported extensions. The Postgres major version is chosen on its merits and pinned per platform; pgvector 1.0.0 is available for PostgreSQL 18 and 19 on CloudNativePG, so the extension image no longer decides it.

## Considered Options

- **pgmq for the queue** (the first version of this ADR). Dropped: the target load needs no SQS-style semantics or topics, a plain outbox and leased rows are simpler, and it pinned the Postgres major version.
- **A BM25 extension (`pg_textsearch`, ParadeDB, VectorChord).** Rejected: none is in CloudNativePG's supported set, and two have non-allowlisted licences.
- **One SQLite file (the earlier Q7 decision).** Rejected: one writer on one host cannot serve concurrent Runs and many agents.
- **SQLite for dev, Postgres later, both behind the interface.** Rejected as two implementations of every port to keep in sync.
- **Postgres plus a dedicated broker, vector store or graph database.** Rejected to keep the stack minimal; each can be added later as an adapter.
- **NATS JetStream.** Rejected: it cannot share a transaction with Postgres.

## Consequences

- An agent is no longer standalone; it needs the data platform running alongside it.
- Graph queries are hand-written recursive SQL; a graph extension is deferred until those prove too slow.
