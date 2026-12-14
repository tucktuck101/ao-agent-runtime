# Data engine: PostgreSQL with pgvector and pgmq, behind ports

All durable state lives in one engine designed to grow with the project: Docker now, Kubernetes with CloudNativePG later, possibly Kata microVMs for agents. The engine is PostgreSQL with pgvector, plus `pg_trgm`, which ships with Postgres. It covers Sessions, the Work-item queue, the journal, audit, the ledger and Memory (keyword search, vector search, graph traversal through recursive queries, time ranges). Blobs live in a content-addressed store: a directory now, S3-compatible object storage later. The message queue is [pgmq](https://github.com/pgmq/pgmq). It is installed as plain SQL by our migrations at a pinned version, so it needs no extension image, and messages commit in the same transaction as the state they belong to. Its visibility timeout is the Work-item lease, and its topics carry later messages between agents. One Run per Session is enforced by a lock row taken in the claim transaction, because pgmq FIFO groups only work within one queue and our priorities are separate queues. Dedup keys live in our own table; the set of queues is fixed and shared by the fleet. Implementation details are in `docs/design/technical-decisions.md` (TD-2 to TD-16).

The engine exposes typed ports (`SessionStore`, `WorkQueue`, `EventBus`, `Journal`, `MemoryStore`, `BlobStore`, `Audit`, `Ledger`). Adapters register through entry points and must pass a shared conformance suite run against real Postgres. Migrations are engine-owned and forward-only; Applications add their own schemas, never altering Harness tables. The engine stays within CloudNativePG's supported extensions (pgvector is an official extension image) and pins the Postgres major version, because the CloudNativePG pgvector image lags new major releases.

## Considered Options

- **One SQLite file (the earlier Q7 decision).** Rejected because it allows one writer on one host and cannot serve the concurrent Runs and shared fleet store required by ADR-0015 (replacing ADR-0009).
- **SQLite for dev, Postgres later, both behind the interface.** Rejected as two implementations of every port to keep in sync.
- **Postgres plus a dedicated broker, vector store or graph database.** Rejected to keep the stack minimal; each can be added later as an adapter.
- **Our own `SKIP LOCKED` queue tables, or NATS JetStream.** pgmq gives SQS-style semantics, FIFO groups and topics while staying transactional; NATS cannot share a transaction with Postgres.

## Consequences

- An agent is no longer standalone; it needs the data layer running alongside it (see ADR-0013).
- Graph queries are hand-written recursive SQL; a graph extension is deferred until those prove too slow.
